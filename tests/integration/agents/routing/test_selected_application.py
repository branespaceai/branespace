"""Real routing configuration, consent and classifier custody on native storage."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from starlette.testclient import TestClient

from branespace.app.server.features.agents.routing_profiles import AppRoutingProfilesEndpoint
from branespace.app.services.agents.routing.inspection import (
    RouterBindingUnavailable,
    inspect_router_binding,
)
from branespace.app.services.agents.routing_profiles.authority import (
    routing_grant_states,
    routing_profile_grant_requests,
)
from branespace.app.services.agents.routing_profiles.errors import (
    RoutingProfileConflict,
    RoutingProfileOutcomeUnknown,
)
from branespace.app.services.agents.routing_profiles.reviews import RoutingProfileReviews
from branespace.app.services.agents.routing_profiles.service import RoutingProfiles
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.management.settings.commands import replace_plugin_settings
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.features.agents.routing_profiles.routes import router
from tests.integration.agents.routing.runtime_fixture import (
    MODEL_ID,
    MODEL_PROVIDER,
    ROUTER_AVAILABLE,
    ROUTER_PLUGIN,
    ROUTER_PROVIDER,
    RuntimeFixture,
)
from tests.integration.substrate.persistence import test_runtime_storage as runtime_native


class SessionFaults:
    def __init__(self, selected):
        self.selected = selected
        self.mode = None
        self.fail_read = False

    def __getattr__(self, name):
        return getattr(self.selected, name)

    @contextmanager
    def session(self, **kwargs):
        readonly = kwargs.get("readonly", False)
        if readonly and self.fail_read:
            self.fail_read = False
            raise ConversationStorageError("synthetic-private-read-failure")
        mode = None if readonly else self.mode
        if not readonly:
            self.mode = None
        with self.selected.session(**kwargs) as session:
            if mode == "receipt":
                with patch.object(
                    session.idempotency, "complete", side_effect=LookupError("injected")
                ):
                    yield session
            else:
                yield session
        if mode == "close":
            raise ConversationStorageError("synthetic-private-close-failure")
        if mode == "readback":
            self.fail_read = True


class RoutingApplicationContract:
    def prepare(self, *, provider=None):
        self.fixture = RuntimeFixture(
            storage_provider=self.provider if provider is None else provider
        )
        self.addCleanup(self.fixture.close)
        self.profile = self.fixture.create_profile(authorize=False)
        return self.fixture

    def command(self, key="application-create"):
        return dict(
            operation="create",
            command_origin="local.http",
            idempotency_key=key,
            display_name="Selected storage router",
            router_provider_id=ROUTER_PROVIDER,
            candidates=self.profile.document.candidates,
            fallback_alias="answer",
            compaction_provider_id=self.profile.document.compaction_provider_id,
            compaction_provider_plugin_id=self.profile.document.compaction_provider_plugin_id,
        )

    def events(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events()

    def test_http_configuration_consent_and_historical_receipts(self):
        f = self.prepare()
        endpoint = AppRoutingProfilesEndpoint(
            home=f.home,
            storage_provider=f.storage_provider,
            plugin_source_roots=(f.root,),
            mounted_runtime=f.mounted,
            presenter_registry=SimpleNamespace(resolve_active_successor=lambda **_: object()),
            shell_origin="http://localhost:5173",
        )
        self.addCleanup(endpoint.close)
        services = SimpleNamespace(
            routing_profiles_endpoint=endpoint,
            local_http_command_authority_verifier=SimpleNamespace(
                verify=lambda **_: LocalHttpCommandAuthorityDecision(
                    True, "fixture", f"app_home:{f.home}"
                )
            ),
        )
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_http_services] = lambda: services
        headers = {
            "Authorization": "Bearer synthetic",
            "Origin": "http://localhost:5173",
            "Branespace-Presenter-Session-Id": str(uuid4()),
        }
        body = {k: v for k, v in self.command().items() if k not in {"operation", "command_origin"}}
        body["candidates"] = [asdict(c) for c in self.profile.document.candidates]
        with TestClient(app) as client:
            choices = client.get("/api/v1/routing-profiles/choices", headers=headers)
            self.assertEqual(choices.status_code, 200, choices.text)
            self.assertEqual(
                [r["router_provider_id"] for r in choices.json()["routers"]], [ROUTER_PROVIDER]
            )
            created = client.post("/api/v1/routing-profiles", headers=headers, json=body)
            self.assertEqual(created.status_code, 201, created.text)
            profile = created.json()["profile"]
            path = "/api/v1/routing-profiles/" + profile["profile_id"]
            fetched = client.get(path, headers=headers)
            self.assertEqual(fetched.status_code, 200, fetched.text)
            self.assertEqual(fetched.json(), profile)
            reviewed = client.get(
                path + "/review", headers=headers, params={"expected_revision": profile["revision"]}
            )
            self.assertEqual(reviewed.status_code, 200, reviewed.text)
            self.assertCountEqual(
                [item["role"] for item in reviewed.json()["requirements"]],
                [
                    "routing_disclosure",
                    "classifier_model",
                    "context_compaction",
                    "compaction_summary",
                ],
            )
            granted = client.post(
                path + "/authorize",
                headers=headers,
                json={
                    "review_id": reviewed.json()["review_id"],
                    "expected_revision": profile["revision"],
                    "idempotency_key": "grant",
                },
            )
            self.assertEqual(granted.status_code, 200, granted.text)
            self.assertTrue(granted.json()["authorized"])
            status = client.get(
                path + "/availability",
                headers=headers,
                params={"expected_revision": profile["revision"]},
            )
            self.assertEqual(status.status_code, 200, status.text)
            self.assertEqual(status.json()["state"], "available")
            deleted = client.request(
                "DELETE",
                path,
                headers=headers,
                json={
                    "expected_revision": profile["revision"],
                    "idempotency_key": "delete",
                },
            )
            self.assertEqual(deleted.status_code, 200, deleted.text)
            self.assertEqual(deleted.json()["profile"]["status"], "deleted")
            replay = client.post("/api/v1/routing-profiles", headers=headers, json=body)
            self.assertEqual(replay.status_code, 201, replay.text)
            self.assertEqual(replay.json()["profile"], profile)
        reopened = RoutingProfiles(home=f.home, storage_provider=self.reopen())
        self.assertEqual(reopened.get(profile["profile_id"]).status.value, "deleted")
        self.assertEqual([r.profile_id for r in reopened.list()[0]], [self.profile.profile_id])
        self.assertEqual(f.model_calls(), [])
        self.assertEqual(f.model_events(), ())

    def test_function_tool_candidates_remain_listed_and_resolvable(self):
        from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
        )
        from tests.integration.substrate.persistence import (
            test_profile_configuration_storage as configuration,
        )

        f = self.prepare()
        with self.provider.session() as session:
            target = (
                configuration.ProfileConfigurationContract.sequential_service(session, full=True)
                .create(
                    preset_id="preset_" + uuid4().hex,
                    document=configuration.tools_fixture.document(empty=True),
                    timestamp=configuration.TIME,
                    **configuration.ORIGIN,
                )
                .record
            )
        candidate = RoutingProfileCandidate(
            "agent",
            SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
            target.preset_id,
            target.revision,
            "Selected tools",
        )
        _, choices = f.profiles.choices()
        self.assertIn((SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY, target), choices)
        record, changed = f.profiles.mutate(
            **(
                self.command()
                | {
                    "candidates": (candidate,),
                    "fallback_alias": "agent",
                }
            )
        )
        self.assertTrue(changed)
        self.assertEqual(record.document.candidates, (candidate,))
        with f.profiles.read() as session:
            self.assertIsNone(session.sequential_presets.get(target.preset_id))
        self.assertEqual(f.model_calls(), [])

    def test_classifier_invocation_requires_exact_reviewed_authority(self):
        f = self.prepare()
        denied = f.invoke()
        self.assertEqual(denied.state, "failed")
        self.assertEqual(f.model_calls(), [])
        f.authorize()
        chosen = f.invoke()
        self.assertEqual((chosen.state, chosen.target_alias), ("selected", "act"), chosen)
        self.assertEqual(len(f.model_calls()), 1)
        f.revoke("routing_disclosure")
        self.assertEqual(f.invoke().state, "failed")
        self.assertEqual(len(f.model_calls()), 1)

    def test_provider_is_required_and_mounted_runtime_cannot_change_it(self):
        f = self.prepare()
        before = self.events()
        with self.assertRaises(TypeError):
            RoutingProfiles(home=f.home)
        with self.assertRaises(TypeError):
            RoutingProfiles(home=f.home, storage_provider=None)
        with self.assertRaises(RouterBindingUnavailable):
            inspect_router_binding(
                f.home, ROUTER_PROVIDER, (f.root,), f.mounted, storage_provider=self.reopen()
            )
        foreign = RoutingProfiles(
            home=f.home,
            storage_provider=self.reopen(),
            plugin_source_roots=(f.root,),
            mounted_runtime=f.mounted,
        )
        with self.assertRaises(RouterBindingUnavailable):
            foreign.mutate(**self.command())
        self.assertEqual(self.events(), before)
        self.assertEqual(f.model_calls(), [])

    def test_receipt_failure_rolls_back_profile_events_and_idempotency(self):
        faults = SessionFaults(self.provider)
        f = self.prepare(provider=faults)
        before = self.events()
        faults.mode = "receipt"
        with self.assertRaises(LookupError):
            f.profiles.mutate(**self.command())
        self.assertEqual(self.events(), before)
        self.assertEqual(f.profiles.list()[0], (self.profile,))
        record, changed = f.profiles.mutate(**self.command())
        self.assertTrue(changed)
        self.assertEqual(f.profiles.get(record.profile_id), record)

    def test_close_and_readback_failures_keep_committed_historical_receipts(self):
        faults = SessionFaults(self.provider)
        f = self.prepare(provider=faults)
        for mode in ("close", "readback"):
            with self.subTest(mode=mode):
                faults.mode = mode
                with self.assertRaises(RoutingProfileOutcomeUnknown) as caught:
                    f.profiles.mutate(**self.command(mode))
                self.assertNotIn("private", str(caught.exception))
                count = len(self.events())
                record, changed = f.profiles.mutate(**self.command(mode))
                self.assertFalse(changed)
                self.assertEqual(len(self.events()), count)
                self.assertEqual(f.profiles.get(record.profile_id), record)

    def test_concurrent_duplicate_creates_one_profile(self):
        f = self.prepare()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: f.profiles.mutate(**self.command()), range(2)))
        self.assertEqual(sum(changed for _, changed in results), 1)
        self.assertEqual(results[0][0], results[1][0])
        self.assertEqual(len(f.profiles.list()[0]), 2)

    def test_changed_settings_reject_saved_review_without_permission_effects(self):
        f = self.prepare()
        surface = {
            "authority_scope": "local_operator",
            "shell_origin": "http://localhost",
            "presenter_session_id": "synthetic-presenter",
        }
        reviews = RoutingProfileReviews(f.profiles, require_presenter=lambda **_: None)
        self.addCleanup(reviews.close)
        review = reviews.inspect(
            profile_id=self.profile.profile_id, expected_revision=self.profile.revision, **surface
        )
        replace_plugin_settings(
            home=f.home,
            storage_provider=f.storage_provider,
            plugin_source_roots=(f.root,),
            plugin_id=ROUTER_PLUGIN,
            settings={
                "classifier_model": {"provider_id": MODEL_PROVIDER, "model_id": MODEL_ID},
                "routing_guidance": "New explicit guidance.",
            },
            expected_revision=f.settings.revision,
            command_origin="local.cli",
        )
        before = self.events()
        with self.assertRaises((RoutingProfileConflict, RouterBindingUnavailable)):
            reviews.authorize(
                profile_id=self.profile.profile_id,
                expected_revision=self.profile.revision,
                review_id=review.review_id,
                idempotency_key="stale-review",
                **surface,
            )
        self.assertEqual(self.events(), before)
        self.assertEqual(f.model_calls(), [])

    def test_authorization_receipt_failure_rolls_back_but_lost_acknowledgement_keeps_grants(self):
        faults = SessionFaults(self.provider)
        f = self.prepare(provider=faults)
        reviews = RoutingProfileReviews(f.profiles, require_presenter=lambda **_: None)
        self.addCleanup(reviews.close)
        surface = dict(
            authority_scope="local_operator",
            shell_origin="http://localhost",
            presenter_session_id="synthetic-presenter",
        )
        review = reviews.inspect(
            profile_id=self.profile.profile_id, expected_revision=self.profile.revision, **surface
        )
        arguments = dict(
            profile_id=self.profile.profile_id,
            expected_revision=self.profile.revision,
            review_id=review.review_id,
            idempotency_key="grant",
            **surface,
        )
        before = self.events()
        faults.mode = "receipt"
        with self.assertRaises(LookupError):
            reviews.authorize(**arguments)
        self.assertEqual(self.events(), before)
        requests = routing_profile_grant_requests(record=self.profile, binding=f.binding())
        with f.profiles.read() as session:
            self.assertTrue(
                all(
                    record is None
                    for record, _ in routing_grant_states(session.scoped_permissions, requests)
                )
            )
        faults.mode = "close"
        with self.assertRaises(RoutingProfileOutcomeUnknown):
            reviews.authorize(**arguments)
        with f.profiles.read() as session:
            self.assertTrue(
                all(
                    record.status.value == "active"
                    for record, _ in routing_grant_states(session.scoped_permissions, requests)
                )
            )
        committed = self.events()
        self.assertTrue(reviews.authorize(**arguments))
        self.assertEqual(self.events(), committed)
        self.assertEqual(f.model_calls(), [])

    def test_foreign_history_cannot_supply_configuration_or_consent(self):
        f = self.prepare()
        publication = f.runtime._publication_metadata
        foreign_id = str(uuid4())
        history = replace(
            publication.history,
            history_id=foreign_id,
            identity=replace(publication.history.identity, history_id=foreign_id),
        )
        runtime = replace(f.runtime, _publication_metadata=replace(publication, history=history))
        before = self.events()
        with (
            patch(
                "branespace.app.services.agents.routing.inspection._runtime", return_value=runtime
            ),
            self.assertRaises(RouterBindingUnavailable),
        ):
            f.profiles.mutate(**self.command())
        self.assertEqual(self.events(), before)
        self.assertEqual(f.model_calls(), [])

    def test_stale_candidate_aborts_reservation_and_can_be_corrected(self):
        f = self.prepare()
        stale = replace(self.profile.document.candidates[0], preset_revision="rev_" + "0" * 32)
        before = self.events()
        with self.assertRaises(RoutingProfileConflict):
            f.profiles.mutate(**(self.command() | {"candidates": (stale,)}))
        self.assertEqual(self.events(), before)
        _, changed = f.profiles.mutate(**self.command())
        self.assertTrue(changed)

    def test_duplicate_receipt_survives_router_disablement(self):
        f = self.prepare()
        record, _ = f.profiles.mutate(**self.command())
        disable_plugin(
            home=f.home,
            storage_provider=f.storage_provider,
            plugin_id=ROUTER_PLUGIN,
            command_origin="local.cli",
        )
        before = self.events()
        self.assertEqual(f.profiles.mutate(**self.command()), (record, False))
        self.assertEqual(self.events(), before)


@unittest.skipUnless(ROUTER_AVAILABLE, "standalone routing plugin required")
class SQLiteRoutingApplicationTests(RoutingApplicationContract, unittest.TestCase):
    setUp = runtime_native.SQLiteRuntimeStorageTests.setUp
    reopen = runtime_native.SQLiteRuntimeStorageTests.reopen


@unittest.skipUnless(
    ROUTER_AVAILABLE and os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"),
    "disposable PostgreSQL and routing plugin required",
)
class PostgreSQLRoutingApplicationTests(RoutingApplicationContract, unittest.TestCase):
    def setUp(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageRevision
        from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

        self.routing_native = PostgreSQLRestoreFixture()
        self.addCleanup(self.routing_native.doCleanups)
        self.routing_native.setUp()
        # Runtime catalog reads and later custody use the limited runtime role,
        # with identity/history captured before any mounted application work.
        with (
            self.routing_native.provider().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.catalog_history = session.history.current()
        identity = self.catalog_history.identity
        self.catalog_revision = CoreStorageRevision(
            identity, 1, "1" * 64, identity.bootstrap_digest
        )
        self.provider = self.reopen()

    def reopen(self):
        # Reopening preserves the original selection; it must not adopt drift.
        return replace(
            self.routing_native.provider(self.catalog_history),
            expected_revision=self.catalog_revision,
        )
