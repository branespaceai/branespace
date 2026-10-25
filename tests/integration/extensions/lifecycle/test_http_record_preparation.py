"""Real HTTP admission of bounded native record preparation, with disposable SQLite."""

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

from fastapi.testclient import TestClient

from branespace.app.server.application.update_preparation import ServerUpdatePreparation
from branespace.app.server.features.extensions.plugin_management.composition import (
    AppPluginLifecycleCommand,
    AppPluginListReader,
)
from branespace.app.server.features.extensions.plugin_management.preparation import (
    WebRecordPreparation,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
)
from branespace.app.services.extensions.management.lifecycle.record_handoff import (
    execute_record_preparation_intent,
)
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.domain_records import test_plugin_record_activation as records
from tests.integration.extensions.lifecycle.test_http_plugin_lifecycle import (
    AUTHORIZATION,
    identity_body,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService


class HttpRecordPreparationTests(unittest.TestCase):
    setUp = records.SQLiteRecordSchemaPreparationTests.setUp
    catalog_count = records.SQLiteRecordSchemaPreparationTests.catalog_count

    @contextmanager
    def client(self, *, computer_busy=False, stage_allowed=True, wait=0.0):
        self.staged, self.requested = [], []
        self.stage_allowed = stage_allowed
        self.rollovers = []

        def stage(intent):
            if not self.stage_allowed or self.staged:
                return False
            self.staged.append(intent)
            return True

        bridge = WebRecordPreparation(stage=stage, request=lambda: not self.requested.append(True))
        gate = PluginLifecycleAdmission()
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(KernelStatus(checks=())),
                local_http_command_authority_verifier=FakeAuthorityVerifier(),
                plugin_lifecycle_command=AppPluginLifecycleCommand(
                    app_home=self.home,
                    plugin_source_roots=(self.sources,),
                    storage_provider=self.storage,
                    lifecycle_admission=gate,
                    record_preparation=bridge,
                ),
                plugin_list_reader=AppPluginListReader(
                    app_home=self.home,
                    plugin_source_roots=(self.sources,),
                    storage_provider=self.storage,
                ),
                request_record_preparation=bridge.request_after_response,
                request_runtime_rollover=lambda: not self.rollovers.append(True),
            )
        )
        self.owner = ServerUpdatePreparation(
            http=app.state.http_update_admission,
            owners=(),
            lifecycle=gate,
            memory=None,
            computer=SimpleNamespace(has_active_work=lambda: computer_busy),
            settlement_wait_seconds=wait,
        )
        self.http = app.state.http_update_admission
        bridge.bind(self.owner)
        with TestClient(app) as client:
            client.portal.call(self.owner.start)
            entry = next(
                x
                for x in client.get("/api/v1/plugins").json()["entries"]
                if x["plugin_id"] == self.plugin_id
            )
            self.body = identity_body(entry)
            yield client

    def post(self, client):
        return client.post(
            f"/api/v1/plugins/{self.plugin_id}/activate", headers=AUTHORIZATION, json=self.body
        )

    def test_acceptance_is_not_activation_and_native_completion_reuses_exact_shared_rules(self):
        with self.client() as client:
            response = self.post(client)
            self.assertEqual(response.status_code, 202, response.text)
            payload = response.json()
            self.assertEqual(
                set(payload),
                {
                    "plugin_id",
                    "name",
                    "version",
                    "manifest_digest",
                    "runtime_artifact_revision",
                    "preparation_accepted",
                    "runtime_reconciliation",
                },
            )
            self.assertTrue(payload["preparation_accepted"])
            self.assertEqual(payload["runtime_reconciliation"], "managed_reconnect")
            self.assertEqual(len(self.staged), 1)
            self.assertEqual(self.requested, [True])
            self.assertEqual(self.rollovers, [])
            self.assertEqual(self.catalog_count(), 0)
            self.assertEqual(self.post(client).status_code, 503)
            self.assertEqual(len(self.staged), 1)
        with personal_storage_maintenance(self.home) as custody:
            outcome = execute_record_preparation_intent(
                home=self.home,
                plugin_source_roots=(self.sources,),
                intent=self.staged[0],
                custody=custody,
            )
        self.assertTrue(outcome.activated)
        self.assertEqual(outcome.manifest_digest, payload["manifest_digest"])
        self.assertGreater(self.catalog_count(), 0)

    def test_record_plugin_runtime_artifact_pin_survives_preparation_required_result(self):
        path = self.sources / "catalog_item" / "plugin.json"
        manifest = json.loads(path.read_text())
        manifest["entrypoints"] = {"python": "runtime_fixture:register"}
        manifest["runtime_artifacts"] = ["runtime_fixture.py"]
        path.write_text(json.dumps(manifest))
        (path.parent / "runtime_fixture.py").write_text("def register(context): pass\n")
        from tests.integration.extensions.lifecycle.test_http_plugin_lifecycle import real_route_app

        with TestClient(real_route_app(app_home=self.home, source_root=self.sources)) as plain:
            entry = next(
                x
                for x in plain.get("/api/v1/plugins").json()["entries"]
                if x["plugin_id"] == self.plugin_id
            )
            self.body = identity_body(entry)
            refused = self.post(plain)
            self.assertEqual(refused.status_code, 200)
            self.assertFalse(refused.json()["activated"])
            self.assertIsNone(refused.json()["runtime_artifact_revision"])
            self.assertIn("native Branespace CLI", refused.json()["failure_detail"])
        with self.client() as client:
            response = self.post(client)
            self.assertEqual(response.status_code, 202, response.text)
            revision = response.json()["runtime_artifact_revision"]
            self.assertIsInstance(revision, str)
            self.assertEqual(self.staged[0].runtime_artifact_revision, revision)
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                failures = session.events.list_events_by_type(
                    event_types=("kernel.plugin.activation.failed",)
                )
                self.assertTrue(failures)
                self.assertEqual(failures[-1].payload["runtime_artifact_revision"], revision)
        with personal_storage_maintenance(self.home) as custody:
            outcome = execute_record_preparation_intent(
                home=self.home,
                plugin_source_roots=(self.sources,),
                intent=self.staged[0],
                custody=custody,
            )
        self.assertTrue(outcome.activated)
        self.assertEqual(outcome.runtime_artifact_revision, revision)

    def test_other_finite_request_is_not_exempt_and_explicit_retry_can_succeed(self):
        with self.client() as client:
            other = self.http._enter("new_work")
            try:
                self.assertEqual(self.post(client).status_code, 422)
                self.assertEqual(self.staged, [])
                self.assertEqual(self.requested, [])
            finally:
                self.http._completed(other)
            self.assertEqual(self.post(client).status_code, 202)

    def test_busy_computer_refuses_before_staging_and_restores_intake(self):
        with self.client(computer_busy=True) as client:
            self.assertEqual(self.post(client).status_code, 422)
            self.assertEqual(self.staged, [])
            self.assertEqual(self.requested, [])
            self.assertEqual(client.get("/api/v1/plugins").status_code, 200)
            self.assertEqual(self.catalog_count(), 0)

    def test_competing_native_transition_refuses_before_acceptance_and_releases_hold(self):
        with self.client(stage_allowed=False) as client:
            self.assertEqual(self.post(client).status_code, 422)
            self.assertEqual(self.staged, [])
            self.assertEqual(self.requested, [])
            self.stage_allowed = True
            self.assertEqual(self.post(client).status_code, 202)

    def test_concurrent_requests_accept_only_one_native_attempt(self):
        with self.client(wait=1.0) as client, ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.post(client).status_code, range(4)))
            self.assertEqual(results.count(202), 1, results)
            self.assertTrue(all(code in (202, 422, 503) for code in results), results)
            self.assertEqual(len(self.staged), 1)
            self.assertEqual(self.requested, [True])
            self.assertEqual(self.catalog_count(), 0)


class RecordPreparationFinalizerTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, *, cancelled):
        import asyncio
        import threading

        from starlette.requests import Request

        from branespace.surfaces.http.application.runtime_reconciliation import (
            RuntimeRolloverAfterResponseMiddleware,
        )
        from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
            PluginRecordPreparationProjection,
        )
        from branespace.surfaces.http.features.extensions.plugin_management.routes import (
            post_plugin_activate,
        )

        started, release = threading.Event(), threading.Event()
        calls = []

        def activate(**_kwargs):
            calls.append("dispatch")
            started.set()
            if cancelled and not release.wait(3):
                raise RuntimeError("test worker was not released")
            return PluginRecordPreparationProjection(
                plugin_id="ai.branespace.fixture.http",
                name="Fixture",
                version="0.1.0",
                manifest_digest="sha256:" + "a" * 64,
                runtime_artifact_revision=None,
            )

        services = HttpServices(
            status_service=StaticStatusService(KernelStatus(checks=())),
            local_http_command_authority_verifier=FakeAuthorityVerifier(),
            plugin_lifecycle_command=SimpleNamespace(activate=activate),
        )
        body = json.dumps(identity_body()).encode()

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            calls.append(message["type"])
            if message["type"] == "http.response.body":
                raise OSError("test response delivery failed")

        async def inner(scope, receive, send):
            response = await post_plugin_activate(
                request=Request(scope, receive),
                plugin_id="ai.branespace.fixture.http",
                services=services,
                authorization=[AUTHORIZATION["Authorization"]],
            )
            await response(scope, receive, send)

        middleware = RuntimeRolloverAfterResponseMiddleware(
            inner,
            requester=lambda: calls.append("wrong_rollover"),
            preparation_requester=lambda: calls.append("prepare"),
        )
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/plugins/fixture/activate",
            "headers": [],
            "query_string": b"",
        }
        task = asyncio.create_task(middleware(scope, receive, send))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            if cancelled:
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertEqual(calls, ["dispatch", "prepare"])
            else:
                with self.assertRaises(OSError):
                    await task
                self.assertEqual(
                    calls, ["dispatch", "http.response.start", "http.response.body", "prepare"]
                )
        finally:
            release.set()

    async def test_lost_response_still_arms_exact_preparation_once(self):
        await self.exercise(cancelled=False)

    async def test_repeated_cancellation_settles_dispatched_attempt_and_arms_once(self):
        await self.exercise(cancelled=True)
