"""Disposable canonical configuration and exact routing-disclosure consent."""

import json
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.routing_profiles.authority import (
    require_routing_profile_authority,
    routing_profile_grant_requests,
)
from branespace.app.services.agents.routing_profiles.errors import (
    RoutingProfileConflict,
    RoutingProfileUnavailable,
)
from branespace.app.services.agents.routing_profiles.reviews import RoutingProfileReviews
from branespace.app.services.agents.routing_profiles.service import RoutingProfiles
from branespace.data_layer.sqlite.agents.composition_presets.store import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.agents.routing_presets.store import SQLiteRoutingProfileStore
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    AgentRunCompositionPresetDocument,
    new_preset_id,
)
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
from branespace.kernel.domain.agents.routing.disclosure import RoutingProfileDisclosureScope
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetService,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService

TIME = "2026-10-01T12:00:00.000Z"


class RoutingProfilesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name).resolve()
        initialize_selected_core(self.home)
        self.database = database_path(self.home)
        self.provider = SQLiteConversationStorageProvider(self.database)
        self.current = True
        # This suite isolates detached CRUD/review receipts. Mounted compaction
        # authority and model custody are exercised in test_invocation.
        from unittest.mock import patch

        compaction = patch(
            "branespace.app.services.agents.routing_profiles.reviews.compaction_grants",
            return_value=((), "fixture-policy"),
        )
        compaction.start()
        self.addCleanup(compaction.stop)
        scope = ModelInferenceAuthorityScope.from_parts(
            provider_id="fixture.model",
            provider_plugin_id="fixture.model.plugin",
            provider_class="deterministic_test",
            model_id="synthetic",
            data_egress_class="local_process",
            connection_type_id=None,
        )
        self.binding = SimpleNamespace(
            runtime=SimpleNamespace(
                active_capabilities=SimpleNamespace(descriptors_for=lambda _: ())
            ),
            provider_id="fixture.router",
            plugin_id="fixture.router.plugin",
            display_name="Friendly router",
            manifest_digest="sha256:" + "1" * 64,
            runtime_artifact_revision="sha256:" + "2" * 64,
            settings_revision=None,
            require_current=self.require_current,
            require_session_current=self.require_current,
            require_runtime_current=lambda *_: self.require_current(None),
            classifier=SimpleNamespace(
                provider_id="fixture.model",
                provider_plugin_id="fixture.model.plugin",
                model_id="synthetic",
                authority_scope=scope,
            ),
        )
        self.patch = patch(
            "branespace.app.services.agents.routing_profiles.service.inspect_router_binding",
            side_effect=lambda *args, **kwargs: self.binding,
        )
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.profiles = RoutingProfiles(home=self.home, storage_provider=self.provider)
        self.target = self.create_target()
        self.candidate = RoutingProfileCandidate(
            "basic",
            AGENT_RUN_COMPOSITION_PRESET_FAMILY,
            self.target.preset_id,
            self.target.revision,
            "Short answers",
        )
        self.now = 1.0
        self.present = True
        self.surface = dict(
            authority_scope=f"app_home:{self.home}",
            shell_origin="http://localhost:5173",
            presenter_session_id="fixture-presenter",
        )
        self.reviews = RoutingProfileReviews(
            self.profiles, require_presenter=self.presenter, clock=lambda: self.now
        )
        self.addCleanup(self.reviews.close)

    def require_current(self, session, *, scope=None):
        if not self.current:
            raise RoutingProfileConflict("fixture_route_changed")

    def presenter(self, **kwargs):
        if not self.present:
            raise RoutingProfileUnavailable("fixture_presenter_changed")

    def create_target(self):
        with closing(connect_existing_database(self.database)) as database:
            return (
                AgentRunCompositionPresetService(
                    presets=SQLiteAgentRunCompositionPresetStore(database),
                    events=SQLiteEventStore(database),
                    transactions=SQLiteUnitOfWork(database),
                )
                .create(
                    preset_id=new_preset_id(),
                    document=AgentRunCompositionPresetDocument(
                        "Basic",
                        "fixture.basic",
                        "fixture.basic.plugin",
                        "fixture.model",
                        "fixture.model.plugin",
                        "synthetic",
                    ),
                    timestamp=TIME,
                    command_origin="local.cli",
                    actor_id="fixture",
                )
                .record
            )

    def create(self, key="create", **overrides):
        values = dict(
            operation="create",
            idempotency_key=key,
            command_origin="local.cli",
            display_name="Route",
            router_provider_id="fixture.router",
            candidates=(self.candidate,),
            fallback_alias="basic",
        )
        values.update(overrides)
        return self.profiles.mutate(**values)

    def review(self, record):
        return self.reviews.inspect(
            profile_id=record.profile_id, expected_revision=record.revision, **self.surface
        )

    def authorize(self, record, review, key="authorize"):
        return self.reviews.authorize(
            profile_id=record.profile_id,
            expected_revision=record.revision,
            review_id=review.review_id,
            idempotency_key=key,
            **self.surface,
        )

    def test_create_replace_delete_and_historical_duplicate(self):
        first, changed = self.create()
        self.assertTrue(changed)
        self.assertEqual(self.profiles.get(first.profile_id), first)
        second, changed = self.profiles.mutate(
            operation="replace",
            profile_id=first.profile_id,
            expected_revision=first.revision,
            idempotency_key="replace",
            command_origin="local.cli",
            display_name="New",
            router_provider_id="fixture.router",
            candidates=(self.candidate,),
            fallback_alias=None,
        )
        self.assertTrue(changed)
        self.assertNotEqual(second.revision, first.revision)
        duplicate, changed = self.create()
        self.assertEqual(duplicate, first)
        self.assertFalse(changed)
        with self.assertRaises(RoutingProfileConflict):
            self.profiles.mutate(
                operation="delete",
                profile_id=first.profile_id,
                expected_revision=first.revision,
                idempotency_key="stale",
                command_origin="local.cli",
            )
        deleted, _ = self.profiles.mutate(
            operation="delete",
            profile_id=second.profile_id,
            expected_revision=second.revision,
            idempotency_key="delete",
            command_origin="local.cli",
        )
        self.assertEqual(deleted.status.value, "deleted")
        self.assertEqual(self.profiles.list(), ((), None))
        self.assertEqual(self.create()[0], first)

    def test_recursive_and_stale_candidates_have_no_command_effect(self):
        with self.assertRaises(ValueError):
            replace(self.candidate, family="profile.routing.preset.v1")
        with self.assertRaises(RoutingProfileConflict):
            self.create(candidates=(replace(self.candidate, preset_revision="rev_" + "a" * 32),))
        self.assertEqual(self.profiles.list(), ((), None))
        self.current = False
        with self.assertRaises(RoutingProfileConflict):
            self.create()
        self.assertEqual(self.profiles.list(), ((), None))

    def test_projection_and_historical_event_corruption_fail_closed(self):
        record, _ = self.create()
        with closing(connect_existing_database(self.database)) as database:
            store = SQLiteRoutingProfileStore(database)
            event_id, _ = store.event_for_revision(record.profile_id, record.revision)
            row = database.execute(
                "SELECT payload_json FROM events WHERE id=?", (event_id,)
            ).fetchone()
            event_id = (
                SQLiteEventStore(database)
                .append(
                    event_type="fixture.invalid",
                    source="kernel.profile.routing_presets",
                    payload=json.loads(row[0]),
                    actor_id="fixture",
                )
                .id
            )
            with self.assertRaises(ValueError):
                store.record_at_event(event_id)
            with self.assertRaises(ValueError):
                store.get(record.profile_id)

    def test_destination_authority_is_bound_to_the_saved_profile_revision(self):
        from unittest.mock import patch

        from branespace.app.services.agents.routing.target_authority import (
            require_routed_destination_authority,
        )

        with patch(
            "branespace.app.services.agents.routing.target_authority.inspect_agent_run_model_authority",
            return_value=SimpleNamespace(conjunction_active=True),
        ) as inspect:
            require_routed_destination_authority(
                home=self.home,
                plugin_source_roots=(),
                mounted_runtime=None,
                storage_provider=self.provider,
                selected=SimpleNamespace(
                    family=AGENT_RUN_COMPOSITION_PRESET_FAMILY, record=self.target
                ),
                has_attachments=False,
            )
        self.assertEqual(inspect.call_args.kwargs["preset_id"], self.target.preset_id)
        self.assertEqual(inspect.call_args.kwargs["expected_preset_revision"], self.target.revision)

    def test_duplicate_exact_grants_are_committed_once_and_payload_collisions_reject(self):
        from branespace.app.services.agents.routing_profiles.authority import canonical_grants

        record, _ = self.create()
        request = routing_profile_grant_requests(record=record, binding=self.binding)[0]
        self.assertEqual(canonical_grants((request, request)), (request[1],))
        # A malformed producer cannot silently choose one of two payloads for
        # the same identity, even before the normal grant constructor validates it.
        altered = SimpleNamespace(grant=request[1].grant, authority_scope={"different": True})
        with self.assertRaisesRegex(RoutingProfileConflict, "routing_review_grant_collision"):
            canonical_grants((request, (request[0], altered, request[2], request[3])))

    def test_disclosure_grants_exact_router_and_classifier_but_no_destination(self):
        record, _ = self.create()
        review = self.review(record)
        self.assertEqual(len(review.requests), 2)
        with (
            closing(connect_existing_database(self.database)) as database,
            self.assertRaises(RoutingProfileUnavailable),
        ):
            require_routing_profile_authority(
                SQLiteScopedPermissionGrantStore(database), record=record, binding=self.binding
            )
        self.assertFalse(self.authorize(record, review))
        self.assertTrue(self.authorize(record, review))
        with closing(connect_existing_database(self.database)) as database:
            require_routing_profile_authority(
                SQLiteScopedPermissionGrantStore(database), record=record, binding=self.binding
            )
            callers = {
                row[0]
                for row in database.execute("SELECT caller_plugin_id FROM scoped_permission_grants")
            }
            self.assertEqual(callers, {"ai.branespace.core.conversations", "fixture.router.plugin"})
        self.binding = SimpleNamespace(
            **(vars(self.binding) | {"runtime_artifact_revision": "sha256:" + "3" * 64})
        )
        with self.assertRaises(RoutingProfileConflict):
            self.review(record)

    def test_expiry_revocation_aba_and_parent_retirement_refuse_authorization(self):
        record, _ = self.create()
        review = self.review(record)
        self.now += 60
        with self.assertRaises(RoutingProfileConflict):
            self.authorize(record, review)
        review = self.review(record)
        self.present = False
        with self.assertRaises(RoutingProfileUnavailable):
            self.authorize(record, review)
        self.present = True
        self.authorize(record, review)
        current = self.review(record)
        request = current.requests[0][1]
        from dataclasses import asdict

        with closing(connect_existing_database(self.database)) as database:
            grants = ScopedPermissionGrantService(
                grants=SQLiteScopedPermissionGrantStore(database),
                events=SQLiteEventStore(database),
                transactions=SQLiteUnitOfWork(database),
            )
            grants.revoke(**asdict(request.grant), actor_id="fixture")
            grants.grant_many(requests=(request,), actor_id="fixture")
        with self.assertRaises(RoutingProfileConflict):
            self.authorize(record, current, "aba")

    def test_scope_changes_with_candidates_fallback_profile_and_release(self):
        record, _ = self.create()
        scope = RoutingProfileDisclosureScope.from_profile(record)
        variants = [
            replace(record, revision="rev_" + "f" * 32),
            replace(record, document=replace(record.document, fallback_alias=None)),
            replace(
                record,
                document=replace(record.document, router_manifest_digest="sha256:" + "4" * 64),
            ),
            replace(
                record,
                document=replace(
                    record.document,
                    candidates=(replace(self.candidate, description="Different intent"),),
                ),
            ),
        ]
        for changed in variants:
            self.assertNotEqual(
                scope.digest, RoutingProfileDisclosureScope.from_profile(changed).digest
            )
        self.assertNotEqual(
            scope.digest,
            routing_profile_grant_requests(record=record, binding=self.binding)[0][
                1
            ].grant.authority_scope_digest,
        )

    def test_historical_receipt_rejects_invalid_family_and_previous_revision(self):
        for field, value in (("family", "wrong"), ("previous_revision", "rev_" + "1" * 32)):
            record, _ = self.create(key=field)
            with (
                self.subTest(field=field),
                closing(connect_existing_database(self.database)) as database,
            ):
                store = SQLiteRoutingProfileStore(database)
                event_id, _ = store.event_for_revision(record.profile_id, record.revision)
                before = database.execute(
                    "SELECT payload_json FROM events WHERE id=?", (event_id,)
                ).fetchone()[0]
                payload = json.loads(before)
                payload[field] = value
                event_id = (
                    SQLiteEventStore(database)
                    .append(
                        event_type="kernel.profile.routing_preset.replaced",
                        source="kernel.profile.routing_presets",
                        payload=payload,
                        actor_id="fixture",
                    )
                    .id
                )
                with self.assertRaises(ValueError):
                    store.record_at_event(event_id)
                database.rollback()

    def test_http_crud_review_authorize_and_closed_input(self):
        from uuid import uuid4

        from fastapi import FastAPI
        from starlette.testclient import TestClient

        from branespace.app.server.features.agents.routing_profiles import (
            AppRoutingProfilesEndpoint,
        )
        from branespace.kernel.domain.governance.http_command_authority import (
            LocalHttpCommandAuthorityDecision,
        )
        from branespace.surfaces.http.application.dependencies import get_http_services
        from branespace.surfaces.http.features.agents.routing_profiles.routes import router

        endpoint = AppRoutingProfilesEndpoint(
            home=self.home,
            mounted_runtime=SimpleNamespace(
                computer_resources=SimpleNamespace(host_generation_id=str(uuid4()))
            ),
            presenter_registry=SimpleNamespace(resolve_active_successor=lambda **kwargs: object()),
            shell_origin="http://localhost:5173",
            storage_provider=self.provider,
        )
        self.addCleanup(endpoint.close)
        services = SimpleNamespace(
            routing_profiles_endpoint=endpoint,
            local_http_command_authority_verifier=SimpleNamespace(
                verify=lambda **kwargs: LocalHttpCommandAuthorityDecision(
                    True, "fixture", f"app_home:{self.home}"
                )
            ),
        )
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_http_services] = lambda: services
        headers = {
            "Authorization": "Bearer fixture",
            "Origin": "http://localhost:5173",
            "Branespace-Presenter-Session-Id": str(uuid4()),
        }
        from dataclasses import asdict

        body = dict(
            display_name="HTTP Router",
            router_provider_id="fixture.router",
            candidates=[asdict(self.candidate)],
            fallback_alias=None,
            idempotency_key="http-create",
        )
        with TestClient(app) as client:
            with patch.object(endpoint._profiles, "choices", return_value=((self.binding,), ())):
                choices = client.get("/api/v1/routing-profiles/choices", headers=headers)
            self.assertEqual(choices.status_code, 200, choices.text)
            self.assertEqual(choices.json()["routers"][0]["display_name"], "Friendly router")
            self.assertEqual(choices.json()["routers"][0]["router_provider_id"], "fixture.router")
            bad = client.post(
                "/api/v1/routing-profiles",
                headers=headers,
                json=body | {"router_plugin_id": "untrusted"},
            )
            self.assertEqual(bad.status_code, 422, bad.text)
            response = client.post("/api/v1/routing-profiles", headers=headers, json=body)
            self.assertEqual(response.status_code, 201, response.text)
            record = response.json()["profile"]
            path = "/api/v1/routing-profiles/" + record["profile_id"]
            fetched = client.get(path, headers=headers)
            self.assertEqual(fetched.status_code, 200, fetched.text)
            self.assertEqual(fetched.json(), record)
            reviewed = client.get(
                path + "/review", headers=headers, params={"expected_revision": record["revision"]}
            )
            self.assertEqual(reviewed.status_code, 200, reviewed.text)
            self.assertEqual(len(reviewed.json()["requirements"]), 2)
            granted = client.post(
                path + "/authorize",
                headers=headers,
                json={
                    "review_id": reviewed.json()["review_id"],
                    "expected_revision": record["revision"],
                    "idempotency_key": "http-grant",
                },
            )
            self.assertEqual(granted.status_code, 200, granted.text)
            self.assertTrue(granted.json()["authorized"])
            deleted = client.request(
                "DELETE",
                path,
                headers=headers,
                json={"expected_revision": record["revision"], "idempotency_key": "http-delete"},
            )
            self.assertEqual(deleted.status_code, 200, deleted.text)
            self.assertEqual(deleted.json()["profile"]["status"], "deleted")

    def test_real_server_assembly_registers_routing_controls_and_closes(self):
        from starlette.testclient import TestClient

        from branespace.app.server.application.main import create_server_app
        from tests.support.plugins.lifecycle import initialized_home

        home = initialized_home(self.home / "assembled")
        app = create_server_app(
            app_home=home,
            plugin_source_roots=(),
            local_shell_authority_handoff_shell_url="http://127.0.0.1:5173/",
            issue_initial_trusted_shell_launch=False,
        )
        self.assertIsNotNone(app.state.services.routing_profiles_endpoint)
        self.assertIsNotNone(app.state.services.routing_submission_endpoint)
        self.assertIs(
            app.state.services.routing_submission_endpoint._catalog,
            app.state.services.remote_tool_endpoint.catalog,
        )
        with TestClient(app) as client:
            result = client.get("/api/v1/routing-profiles")
            self.assertEqual(result.status_code, 401, result.text)
        self.assertTrue(app.state.services.routing_profiles_endpoint._reviews._closed)

    def test_committed_create_with_failed_acknowledgement_is_unknown_then_read_only_receipt(self):
        from branespace.app.services.agents.routing_profiles.commands import RoutingCommand
        from branespace.app.services.agents.routing_profiles.errors import (
            RoutingProfileOutcomeUnknown,
        )

        original = RoutingCommand.completed
        calls = 0

        def check(command, connection):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("fixture readback unavailable")
            return original(command, connection)

        with (
            patch.object(RoutingCommand, "completed", check),
            self.assertRaises(RoutingProfileOutcomeUnknown),
        ):
            self.create()
        records, _ = self.profiles.list()
        self.assertEqual(len(records), 1)
        with patch.object(
            self.profiles,
            "binding",
            side_effect=AssertionError("receipt must not prepare provider"),
        ):
            replay, changed = self.create()
        self.assertFalse(changed)
        self.assertEqual(replay, records[0])

    def test_profile_projection_document_tampering_does_not_change_canonical_intent(self):
        record, _ = self.create()
        with closing(connect_existing_database(self.database)) as database:
            database.execute(
                "UPDATE routing_profiles SET display_name='tampered' WHERE profile_id=?",
                (record.profile_id,),
            )
            with self.assertRaises(ValueError):
                SQLiteRoutingProfileStore(database).get(record.profile_id)

    def test_http_conflict_projection_only_exposes_exact_closed_recovery_codes(self):
        import asyncio

        from fastapi import HTTPException

        from branespace.app.server.features.agents.routing_profiles.endpoint import _boundary
        from branespace.app.services.agents.routing.inspection import RouterBindingUnavailable
        from branespace.surfaces.http.features.agents.routing_profiles.routes import _call

        canary = "private provider settings must not cross the boundary"
        for error, code in (
            (
                RoutingProfileConflict("routing_profile_router_changed"),
                "routing_profile_router_changed",
            ),
            (
                RoutingProfileConflict("routing_profile_revision_changed"),
                "routing_profile_revision_changed",
            ),
            (RoutingProfileConflict("routing_destination_changed"), None),
            (RoutingProfileConflict(canary), None),
            (RoutingProfileConflict("routing_profile_router_changed", canary), None),
            (RouterBindingUnavailable("routing_profile_router_changed"), None),
            (ValueError("routing_profile_router_changed"), None),
            (TypeError(canary), None),
        ):
            with self.subTest(error=type(error).__name__, code=code):

                def callback(error=error):
                    with _boundary():
                        raise error

                with self.assertRaises(HTTPException) as caught:
                    asyncio.run(_call(callback))
                self.assertEqual(caught.exception.status_code, 409)
                self.assertEqual(caught.exception.headers, {"Cache-Control": "no-store"})
                detail = caught.exception.detail
                self.assertNotIn(canary, str(detail))
                if code is None:
                    self.assertIsInstance(detail, str)
                else:
                    self.assertEqual(detail, {"code": code})

    def test_changed_destination_is_visible_in_review_without_router_conflict(self):
        record, _ = self.create()
        with closing(connect_existing_database(self.database)) as database:
            AgentRunCompositionPresetService(
                presets=SQLiteAgentRunCompositionPresetStore(database),
                events=SQLiteEventStore(database),
                transactions=SQLiteUnitOfWork(database),
            ).delete(
                preset_id=self.target.preset_id,
                expected_revision=self.target.revision,
                timestamp="2026-10-01T12:00:01.000Z",
                command_origin="local.cli",
                actor_id="fixture",
            )
        review = self.review(record)
        self.assertEqual(review.destinations, ((self.candidate, None),))
        with self.assertRaises(RoutingProfileConflict):
            self.authorize(record, review)
