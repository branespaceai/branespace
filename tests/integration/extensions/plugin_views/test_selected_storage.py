"""Selected-provider view and ordinary capability workflows through HTTP."""

import inspect
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage import selection
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.capabilities.invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyOutcomeUnknown,
)
from branespace.app.services.governance.local_access.http_capability_invocations import commands
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.extensions.plugin_views.selected_storage_fixture import SelectedViewFixture
from tests.integration.extensions.plugin_views.test_http_plugin_views import AUTHORIZATION
from tests.integration.substrate.persistence import test_conversation_storage as persistence
from tests.support.http.fakes import FakeAuthorityVerifier


class SelectedViewContract(SelectedViewFixture):
    def catalog(self):
        response = self.client.get("/api/v1/plugin-view-types", headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        self.views = response.json()["view_types"]

    def test_capability_http_receipt_trace_and_conflict_use_composed_store(self):
        body = dict(
            caller_plugin_id="example.calendar",
            capability_name="calendar.shift",
            provider_id="example.calendar.operation",
            payload={"value": 2},
        )
        headers = AUTHORIZATION | {"Idempotency-Key": str(uuid4())}
        with patch.object(
            selection, "select_core_storage", side_effect=AssertionError("reselected")
        ):
            preflight = self.client.get(
                "/api/v1/capability-invocations/local-http-preflight",
                headers=AUTHORIZATION,
                params={key: value for key, value in body.items() if key != "payload"},
            )
            self.assertEqual(preflight.status_code, 200, preflight.text)
            self.assertEqual(preflight.json()["preflight_state"], "ready")
            for expected in ("completed", "duplicate_completed"):
                response = self.client.post(
                    "/api/v1/capability-invocations", headers=headers, json=body
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["result_state"], expected)
            response = self.client.post(
                "/api/v1/capability-invocations",
                headers=headers,
                json=body | {"payload": {"value": 4}},
            )
            self.assertEqual(response.status_code, 409)
            self.assertEqual(self.calls(), 1)
            traces = list_capability_invocation_traces(
                home=self.home, storage_provider=self.reopen()
            )
            self.assertEqual(len(traces.traces), 1)
            self.assertEqual(traces.traces[0].invocation_state, "succeeded")
            projected = self.client.get("/api/v1/capability-invocations/traces")
            self.assertEqual(projected.status_code, 200, projected.text)
            self.assertEqual(len(projected.json()["traces"]), 1)

    def test_foreign_prepared_history_cannot_reserve_or_dispatch(self):
        self.catalog()
        original = commands.prepare_local_http_capability_provider_invocation

        def foreign(**kwargs):
            prepared = original(**kwargs)
            runtime = prepared.runtime_loading_result
            metadata = runtime._publication_metadata
            history = replace(
                metadata.history,
                identity=replace(metadata.history.identity, store_id=str(uuid4())),
            )
            return replace(
                prepared,
                runtime_loading_result=replace(
                    runtime, _publication_metadata=replace(metadata, history=history)
                ),
            )

        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            before = session.events.list_events()
        with patch.object(
            commands, "prepare_local_http_capability_provider_invocation", side_effect=foreign
        ):
            self.assertEqual(self.invoke(self.request()), {"outcome": "refused"})
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events(), before)
        self.assertEqual(self.calls(), 0)

    def test_private_body_is_not_processed_without_http_authority(self):
        services = replace(
            self.services,
            local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=False),
        )
        with TestClient(create_asgi_app(services=services)) as client:
            for path in ("/api/v1/capability-invocations", "/api/v1/plugin-view-operations/invoke"):
                response = client.post(path, headers=AUTHORIZATION, content='{"private-sentinel":')
                self.assertEqual(response.status_code, 401, response.text)
                self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(self.calls(), 0)

    def test_asset_read_and_disabled_view_retain_composed_store(self):
        self.catalog()
        view = self.views[0]
        coordinate = {key: value for key, value in self.request().items() if key in view}
        asset = view["assets"][0]
        body = coordinate | {
            "asset_role": asset["role"],
            **{key: value for key, value in asset.items() if key != "role"},
        }
        with patch.object(
            selection, "select_core_storage", side_effect=AssertionError("reselected")
        ):
            response = self.client.post(
                "/api/v1/plugin-view-assets/read", headers=AUTHORIZATION, json=body
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["content_digest"], asset["content_digest"])
            self.disable(view["declaring_plugin_id"])
            response = self.client.post(
                "/api/v1/plugin-view-assets/read", headers=AUTHORIZATION, json=body
            )
            self.assertEqual(response.status_code, 503, response.text)
            self.assertEqual(self.invoke(self.request()), {"outcome": "refused"})
        self.assertEqual(self.calls(), 0)

    def disable(self, plugin_id):
        return disable_plugin(
            home=self.home,
            plugin_id=plugin_id,
            plugin_source_roots=(self.sources,),
            command_origin="local.cli",
            storage_provider=self.provider,
        )

    def test_revocation_after_effect_withholds_result_and_never_replays(self):
        self.catalog()
        handler = self.runtime.loading_result.provider_handlers[0]
        inspect.unwrap(handler.handler).__globals__["after_effect"] = lambda: self.disable(
            handler.provider_plugin_id
        )
        index = next(
            i
            for i, v in enumerate(self.views)
            if v["declaring_plugin_id"] == handler.provider_plugin_id
        )
        request = self.request(index)
        self.assertEqual(self.invoke(request), {"outcome": "outcome_unknown"})
        self.assertEqual(self.invoke(request), {"outcome": "refused"})
        self.assertEqual(self.calls(), 1)

    def test_failed_handler_and_invalid_response_remain_unreplayed(self):
        self.catalog()
        for value in (13, 14):
            request = self.request(payload={"value": value})
            self.assertEqual(self.invoke(request), {"outcome": "outcome_unknown"})
            self.assertEqual(self.invoke(request), {"outcome": "outcome_unknown"})
        self.assertEqual(self.calls(), 2)

    def test_lost_reservation_acknowledgement_never_starts_handler(self):
        self.catalog()
        request = self.request()
        original = commands.reserve_command_idempotency

        def lost(**kwargs):
            original(**kwargs)
            raise CommandIdempotencyOutcomeUnknown("synthetic lost acknowledgement")

        with patch.object(commands, "reserve_command_idempotency", side_effect=lost):
            self.assertEqual(self.invoke(request), {"outcome": "refused"})
        self.assertEqual(self.invoke(request), {"outcome": "outcome_unknown"})
        self.assertEqual(self.calls(), 0)

    def test_lost_completion_acknowledgement_withholds_result_and_never_replays(self):
        self.catalog()
        request = self.request()
        original = commands.complete_command_idempotency

        def lost(**kwargs):
            original(**kwargs)
            raise CommandIdempotencyOutcomeUnknown("synthetic lost acknowledgement")

        with patch.object(commands, "complete_command_idempotency", side_effect=lost):
            self.assertEqual(self.invoke(request), {"outcome": "outcome_unknown"})
        self.assertEqual(self.invoke(request), {"outcome": "outcome_unknown"})
        self.assertEqual(self.calls(), 1)

    def test_concurrent_duplicate_starts_one_handler(self):
        self.catalog()
        request = self.request()

        def run(_):
            with TestClient(create_asgi_app(services=self.services)) as client:
                return client.post(
                    "/api/v1/plugin-view-operations/invoke", headers=AUTHORIZATION, json=request
                ).json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(run, range(2)))
        self.assertEqual(
            sorted(item["outcome"] for item in outcomes), ["completed", "outcome_unknown"]
        )
        self.assertEqual(self.calls(), 1)

    def test_catalog_and_operations_retain_selected_provider(self):
        with patch.object(
            selection, "select_core_storage", side_effect=AssertionError("reselected")
        ):
            catalog = self.client.get("/api/v1/plugin-view-types", headers=AUTHORIZATION)
            self.assertEqual(catalog.status_code, 200, catalog.text)
            self.views = catalog.json()["view_types"]
            self.assertEqual([view["bridge_version"] for view in self.views], [2, 3])
            for index in (0, 1):
                request = self.request(index)
                self.assertEqual(
                    self.invoke(request), {"outcome": "completed", "result": {"value": 3}}
                )
                self.assertEqual(self.invoke(request), {"outcome": "outcome_unknown"})
            self.assertEqual(self.calls(), 2)
            traces = list_capability_invocation_traces(
                home=self.home, storage_provider=self.reopen()
            )
            self.assertIsNone(traces.database_error)
            self.assertEqual(traces.invalid_trace_count, 0)
            self.assertEqual(len(traces.traces), 2)


class SQLiteSelectedViewTests(SelectedViewContract, unittest.TestCase):
    setUp = SelectedViewFixture.sqlite_setup
    reopen = persistence.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSelectedViewTests(SelectedViewContract, unittest.TestCase):
    setUp = SelectedViewFixture.postgres_setup
    reopen = persistence.PostgreSQLConversationStorageTests.reopen
