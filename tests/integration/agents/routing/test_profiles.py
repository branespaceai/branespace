"""Disposable canonical configuration and exact routing-disclosure consent."""

import asyncio
import json
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.routing_profiles.authority import (
    require_routing_profile_authority,
    routing_profile_grant_requests,
)
from branespace.app.services.agents.routing_profiles.errors import (
    RoutingProfileConflict,
    RoutingProfileUnavailable,
)
from branespace.app.services.agents.routing_profiles.reviews import (
    RoutingProfileReviews,
    routing_profile_availability,
)
from branespace.app.services.agents.routing_profiles.service import RoutingProfiles
from branespace.app.services.extensions.management.update_setup.contracts import item
from branespace.app.services.extensions.management.update_setup.permission_contracts import (
    public_requirements,
)
from branespace.app.services.extensions.management.update_setup.permission_profiles import (
    ProfilePermissions,
)
from branespace.data_layer.sqlite.agents.composition_presets.store import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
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
            require_runtime_current=lambda *_, **__: self.require_current(None),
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

    def test_grant_rechecks_binding_in_its_writer_and_rolls_back_on_revocation(self):
        record, _ = self.create()
        review = self.review(record)
        writers = []

        def presenter(*, _storage_session=None, **_surface):
            if _storage_session is not None:
                _storage_session.require_coherent_read()
                writers.append(_storage_session)
                raise RoutingProfileUnavailable("binding_revoked_after_preliminary_read")

        self.reviews._presenter = presenter
        with self.assertRaises(RoutingProfileUnavailable):
            self.authorize(record, review)
        self.assertEqual(len(writers), 1)
        with closing(connect_existing_database(self.database)) as database:
            self.assertEqual(
                database.execute("SELECT COUNT(*) FROM scoped_permission_grants").fetchone()[0], 0
            )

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
            # Corruption fixtures bypass the event-owned projection deliberately.
            # The public append now rejects this before any event can commit.
            event_id = str(uuid4())
            database.execute("BEGIN")
            database.execute(
                "INSERT INTO events(id,event_type,source,payload_json,actor_id) VALUES (?,?,?,?,?)",
                (event_id, "fixture.invalid", "kernel.profile.routing_presets", row[0], "fixture"),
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

    def test_mounted_readiness_checks_each_destination_once_and_still_reports_a_missing_router(
        self,
    ):
        from branespace.app.services.agents.routing.inspection import RouterBindingUnavailable
        from branespace.app.services.agents.routing_profiles import candidates

        self.profiles.mounted = object()  # inspect_router_binding uses the fixture binding.
        other = self.create_target()
        second = replace(
            self.candidate, alias="other", preset_id=other.preset_id, preset_revision=other.revision
        )
        record, _ = self.create(candidates=(self.candidate, second))
        with patch.object(
            candidates, "_candidate_record", wraps=candidates._candidate_record
        ) as read:
            self.assertEqual(
                routing_profile_availability(self.profiles, record), "needs_permission"
            )
            self.assertEqual(
                [call.args[0] for call in read.call_args_list], list(record.document.candidates)
            )
        with patch.object(
            self.profiles, "binding", side_effect=RouterBindingUnavailable("unavailable")
        ):
            self.assertEqual(routing_profile_availability(self.profiles, record), "unavailable")
            with patch.object(candidates, "_candidate_record", return_value=None):
                self.assertEqual(
                    routing_profile_availability(self.profiles, record), "configuration_changed"
                )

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
        self.assertEqual(
            routing_profile_availability(self.profiles, record), "configuration_changed"
        )
        with self.assertRaises(RoutingProfileConflict):
            self.review(record)

    def test_combined_router_adapter_returns_writer_proof_and_expired_consent_rolls_back(self):
        record, _ = self.create()
        row = item(
            "routing_profile",
            record.profile_id,
            "Route",
            "permissions",
            (),
            profile_id=record.profile_id,
            profile_revision=record.revision,
        )
        adapter = ProfilePermissions(SimpleNamespace(storage_provider=self.provider), self.reviews)
        before = adapter.observe(row, {}, self.surface)
        disclosed = public_requirements(before)
        self.assertEqual(len(disclosed), 2)
        self.assertTrue(
            all(
                entry["label"] and entry["recipient"] and entry["risk_class"] for entry in disclosed
            )
        )
        self.assertIn("fixture.model:synthetic", {entry["recipient"] for entry in disclosed})
        for stop_at in (1, 2):
            checks = []

            def guard(checks=checks, stop_at=stop_at, *, storage_session):
                checks.append(True)
                if len(checks) == stop_at:
                    raise RoutingProfileConflict("combined_review_expired")

            fresh = adapter.observe(row, {}, self.surface, actionable=True)
            with self.assertRaises(RoutingProfileConflict):
                adapter.authorize(
                    fresh, f"expired-{stop_at}", self.surface, require_review_current=guard
                )
            self.assertEqual(adapter.observe(row, {}, self.surface).states, before.states)
        fresh = adapter.observe(row, {}, self.surface, actionable=True)
        proof = adapter.authorize(
            fresh, "combined-allow", self.surface, require_review_current=lambda **_: None
        )
        after = adapter.observe(row, {}, self.surface)
        self.assertEqual(
            proof,
            {
                grant: (record.status.value, revision)
                for grant, (record, revision) in after.states.items()
            },
        )
        self.assertTrue(
            all(status == "active" and revision is not None for status, revision in proof.values())
        )
        with self.assertRaises(RoutingProfileConflict):
            adapter.authorize(
                fresh, "combined-allow", self.surface, require_review_current=lambda **_: None
            )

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
            self.assertEqual(
                routing_profile_availability(self.profiles, record), "needs_permission"
            )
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
                event_id = str(uuid4())
                database.execute("BEGIN")
                database.execute(
                    "INSERT INTO events(id,event_type,source,payload_json,actor_id) VALUES (?,?,?,?,?)",
                    (
                        event_id,
                        "kernel.profile.routing_preset.replaced",
                        "kernel.profile.routing_presets",
                        json.dumps(payload),
                        "fixture",
                    ),
                )
                with self.assertRaises(ValueError):
                    store.record_at_event(event_id)
                database.rollback()

    def routing_endpoint(self):
        from branespace.app.server.features.agents.routing_profiles import (
            AppRoutingProfilesEndpoint,
        )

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
        return endpoint

    def test_http_crud_review_authorize_and_closed_input(self):
        from fastapi import FastAPI
        from starlette.testclient import TestClient

        from branespace.kernel.domain.governance.http_command_authority import (
            LocalHttpCommandAuthorityDecision,
        )
        from branespace.surfaces.http.application.dependencies import get_http_services
        from branespace.surfaces.http.features.agents.routing_profiles.routes import router

        endpoint = self.routing_endpoint()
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

            def availability():
                result = client.get(
                    path + "/availability",
                    headers=headers,
                    params={"expected_revision": record["revision"]},
                )
                self.assertEqual(result.status_code, 200, result.text)
                self.assertIn("no-store", result.headers["Cache-Control"])
                return result.json()

            coordinates = {"profile_id": record["profile_id"], "revision": record["revision"]}
            self.assertEqual(client.get(path + "/availability", headers=headers).status_code, 422)
            stale = client.get(
                path + "/availability",
                headers=headers,
                params={"expected_revision": "rev_" + "0" * 32},
            )
            self.assertEqual(stale.status_code, 409)
            self.assertEqual(stale.json()["detail"], {"code": "routing_profile_revision_changed"})
            for _ in range(3):
                self.assertEqual(availability(), coordinates | {"state": "needs_permission"})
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
            self.assertEqual(availability(), coordinates | {"state": "available"})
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

    def test_review_identifies_changed_and_missing_destinations_without_accepting_either(self):
        from branespace.surfaces.http.features.agents.routing_profiles.contracts import (
            RoutingProfileRejected,
        )

        first = replace(self.candidate, alias="profile_1")
        other = self.create_target()
        second = replace(
            first, alias="profile_2", preset_id=other.preset_id, preset_revision=other.revision
        )
        record, _ = self.create(candidates=(first, second), fallback_alias=first.alias)
        endpoint = self.routing_endpoint()
        surface = self.surface | {"presenter_session_id": str(uuid4())}

        def check_blocked(router, candidate, reason):
            query = dict(profile_id=router.profile_id, expected_revision=router.revision, **surface)
            review = endpoint.review(**query)
            affected, current = review["destinations"]
            self.assertEqual(
                (affected["display_name"], affected["state"], affected["reason"]),
                ("Writing", "unavailable", reason),
            )
            self.assertEqual(
                (affected["alias"], affected["preset_id"], affected["preset_revision"]),
                (candidate.alias, candidate.preset_id, candidate.preset_revision),
            )
            self.assertEqual(
                (current["display_name"], current["state"], current["reason"]),
                (other.document.display_name, "current", None),
            )
            self.assertEqual(endpoint.availability(**query)["state"], "configuration_changed")
            with self.assertRaises(RoutingProfileRejected):
                endpoint.authorize(**query, review_id=review["review_id"], idempotency_key=reason)
            self.assertEqual(self.profiles.get(router.profile_id), router)

        with closing(connect_existing_database(self.database)) as database:
            presets = AgentRunCompositionPresetService(
                presets=SQLiteAgentRunCompositionPresetStore(database),
                events=SQLiteEventStore(database),
                transactions=SQLiteUnitOfWork(database),
            )
            command = dict(
                preset_id=first.preset_id,
                timestamp="2026-10-01T12:00:01.000Z",
                command_origin="local.cli",
                actor_id="fixture",
            )
            updated = presets.replace(
                expected_revision=first.preset_revision,
                document=replace(self.target.document, display_name="Writing"),
                **command,
            ).record
            check_blocked(record, first, "routing_destination_revision_changed")
            accepted = replace(first, preset_revision=updated.revision)
            saved, _ = self.profiles.mutate(
                operation="replace",
                profile_id=record.profile_id,
                expected_revision=record.revision,
                command_origin="local.http",
                idempotency_key="accept-current-version",
                display_name=record.document.display_name,
                router_provider_id="fixture.router",
                candidates=(accepted, second),
                fallback_alias=first.alias,
            )
            query = dict(profile_id=saved.profile_id, expected_revision=saved.revision, **surface)
            refreshed = endpoint.review(**query)
            self.assertEqual(
                [row["state"] for row in refreshed["destinations"]], ["current", "current"]
            )
            self.assertEqual(refreshed["destinations"][0]["preset_revision"], updated.revision)
            self.assertEqual(endpoint.availability(**query)["state"], "needs_permission")

            presets.delete(expected_revision=updated.revision, **command)
            check_blocked(saved, accepted, "routing_destination_unavailable")
            self.assertEqual(
                database.execute("SELECT COUNT(*) FROM scoped_permission_grants").fetchone()[0], 0
            )


class RoutingProfileDisconnectTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from branespace.kernel.domain.substrate.status import KernelStatus
        from branespace.surfaces.http.application.asgi import create_asgi_app
        from branespace.surfaces.http.application.services import HttpServices
        from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

        self.endpoint = Mock(
            spec=("require_surface", "list_profiles", "choices", "get", "review", "availability")
        )
        self.endpoint.list_profiles.return_value = {
            "profiles": [],
            "limit": 50,
            "returned_count": 0,
            "next_after_profile_id": None,
        }
        self.app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(KernelStatus(checks=())),
                local_http_command_authority_verifier=FakeAuthorityVerifier(),
                routing_profiles_endpoint=self.endpoint,
            )
        )

    @staticmethod
    def scope(path, query=b""):
        return {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "scheme": "http",
            "method": "GET",
            "path": path,
            "root_path": "",
            "query_string": query,
            "headers": [
                (b"authorization", b"Bearer fixture"),
                (b"branespace-presenter-session-id", b"8bd96153-8f95-4fe3-853d-c7fc29f850ce"),
            ],
            "client": ("127.0.0.1", 1234),
            "server": ("127.0.0.1", 5678),
        }

    async def request(self, path, *, disconnected=False, query=b"", body=b""):
        pending = True
        messages = []

        async def receive():
            nonlocal pending
            if pending:
                pending = False
                if disconnected:
                    return {"type": "http.disconnect"}
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.Event().wait()

        async def send(message):
            messages.append(message)

        await asyncio.wait_for(self.app(self.scope(path, query), receive, send), timeout=2)
        start = next(message for message in messages if message["type"] == "http.response.start")
        response = b"".join(
            message.get("body", b"")
            for message in messages
            if message["type"] == "http.response.body"
        )
        return start["status"], dict(start["headers"]), json.loads(response)

    async def test_closed_tab_during_routing_reads_never_dispatches_query_and_core_remains_usable(
        self,
    ):
        base = "/api/v1/routing-profiles"
        profile = base + "/preset_" + "1" * 32
        async with self.app.router.lifespan_context(self.app):
            for path, query in (
                (base, b""),
                (base + "/choices", b""),
                (profile, b""),
                (profile + "/review", b"expected_revision=rev_" + b"2" * 32),
                (profile + "/availability", b"expected_revision=rev_" + b"2" * 32),
            ):
                with self.subTest(path=path):
                    status, headers, body = await self.request(path, disconnected=True, query=query)
                    self.assertEqual(status, 400)
                    self.assertEqual(headers[b"cache-control"], b"no-store")
                    self.assertEqual(
                        body, {"detail": "Request disconnected before validation completed."}
                    )
            self.assertEqual(self.endpoint.require_surface.call_count, 5)
            for name in ("list_profiles", "choices", "get", "review", "availability"):
                getattr(self.endpoint, name).assert_not_called()
            status, _, body = await self.request(base)
            self.assertEqual(status, 200)
            self.assertEqual(body["profiles"], [])
            self.endpoint.list_profiles.assert_called_once()

    async def test_invalid_queries_and_forbidden_body_still_fail_before_owner_dispatch(self):
        async with self.app.router.lifespan_context(self.app):
            for query, body in ((b"limit=1&limit=2", b""), (b"unknown=1", b""), (b"", b"x")):
                with self.subTest(query=query, body=body):
                    status, headers, _ = await self.request(
                        "/api/v1/routing-profiles", query=query, body=body
                    )
                    self.assertEqual(status, 422)
                    self.assertEqual(headers[b"cache-control"], b"no-store")
            self.endpoint.list_profiles.assert_not_called()

    async def test_query_preserves_cancellation_and_unexpected_transport_errors(self):
        from starlette.requests import Request

        from branespace.surfaces.http.features.agents.routing_profiles.routes import _query

        for error in (
            asyncio.CancelledError("fixture cancellation"),
            RuntimeError("fixture defect"),
        ):
            with self.subTest(error=type(error).__name__):

                async def receive(error=error):
                    raise error

                with self.assertRaises(type(error)) as raised:
                    await _query(Request(self.scope("/api/v1/routing-profiles"), receive), set())
                self.assertIs(raised.exception, error)

    async def test_forbidden_body_is_rejected_without_reading_remaining_chunks(self):
        from fastapi import HTTPException
        from starlette.requests import Request

        from branespace.surfaces.http.features.agents.routing_profiles.routes import _query

        calls = 0

        async def receive():
            nonlocal calls
            calls += 1
            if calls > 1:
                self.fail("A forbidden GET body must not be buffered or drained.")
            return {"type": "http.request", "body": b"x", "more_body": True}

        with self.assertRaises(HTTPException) as raised:
            await _query(Request(self.scope("/api/v1/routing-profiles"), receive), set())
        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(calls, 1)
