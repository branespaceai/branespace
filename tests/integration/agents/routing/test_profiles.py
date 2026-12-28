"""Disposable canonical configuration and exact routing-disclosure consent."""

import asyncio
import json
import unittest
from contextlib import closing
from dataclasses import replace
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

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
from branespace.data_layer.sqlite.agents.composition_presets.store import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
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
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetService,
)
from tests.support.substrate.home import initialized_home

TIME = "2026-10-01T12:00:00.000Z"


class RoutingProfilesTests(unittest.TestCase):
    def setUp(self):
        self.home = initialized_home(self.enterContext(TemporaryDirectory()))
        self.database = database_path(self.home)
        self.provider = SQLiteConversationStorageProvider(self.database)
        self.current = True
        # This suite isolates detached CRUD/review receipts. Mounted compaction
        # authority and model custody are exercised in test_invocation.
        self.enterContext(
            patch(
                "branespace.app.services.agents.routing_profiles.reviews.compaction_grants",
                return_value=((), "fixture-policy"),
            )
        )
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
        self.enterContext(
            patch(
                "branespace.app.services.agents.routing_profiles.service.inspect_router_binding",
                side_effect=lambda *args, **kwargs: self.binding,
            )
        )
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
        self.assertEqual(
            routing_profile_availability(self.profiles, record), "configuration_changed"
        )
        with self.assertRaises(RoutingProfileConflict):
            self.review(record)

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
