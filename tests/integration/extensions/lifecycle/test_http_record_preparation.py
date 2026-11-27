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
                    "request_id",
                    "monitor_token",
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

    def test_invalid_monitor_seed_cannot_start_and_exact_seed_survives_acceptance(self):
        import hashlib
        import secrets

        with self.client() as client:
            route = f"/api/v1/plugins/{self.plugin_id}/activate"
            for bad in ("x", "x" * 43, "a" * 44):
                refused = client.post(
                    route,
                    headers={
                        **AUTHORIZATION,
                        "Branespace-Preparation-Token": bad,
                    },
                    json=self.body,
                )
                self.assertEqual(refused.status_code, 422)
                self.assertEqual(self.staged, [])
            seed = secrets.token_urlsafe(32)
            accepted = client.post(
                route,
                headers={
                    **AUTHORIZATION,
                    "Branespace-Preparation-Token": seed,
                },
                json=self.body,
            )
            self.assertEqual(accepted.status_code, 202, accepted.text)
            self.assertEqual(accepted.json()["monitor_token"], seed)
            intent = self.staged[0]
            self.assertEqual(accepted.json()["request_id"], intent.request_id)
            self.assertEqual(intent.monitor_token_digest, hashlib.sha256(seed.encode()).hexdigest())
            self.assertNotIn(seed, json.dumps(intent.to_payload()))

    def test_changed_source_and_approval_pins_refuse_before_native_preparation(self):
        from dataclasses import replace
        from uuid import uuid4

        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        with self.client() as client:
            self.assertEqual(self.post(client).status_code, 202)
            intent = self.staged[0]
        with personal_storage_maintenance(self.home) as custody:
            for changed in (
                replace(intent, manifest_digest="sha256:" + "a" * 64),
                replace(intent, runtime_artifact_revision=None),
                replace(intent, storage_history_id=str(uuid4())),
                replace(intent, activation_failure_event_id=str(uuid4())),
            ):
                if changed == intent:
                    continue
                with self.subTest(pin=changed), self.assertRaises(RecordSchemaUnavailable):
                    execute_record_preparation_intent(
                        home=self.home,
                        plugin_source_roots=(self.sources,),
                        intent=changed,
                        custody=custody,
                    )
        self.assertEqual(self.catalog_count(), 0)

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


class InterruptedPreparationRecoveryTests(unittest.TestCase):
    setUp = records.SQLiteRecordSchemaPreparationTests.setUp

    def accept(self):
        import hashlib
        import secrets
        from uuid import uuid4

        from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin
        from branespace.app.services.extensions.management.lifecycle.record_handoff import (
            capture_record_preparation_intent,
        )
        from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN

        token = secrets.token_urlsafe(32)
        command = dict(
            home=self.home,
            plugin_id=self.plugin_id,
            plugin_source_roots=(self.sources,),
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            actor_id="local.http.plugin.lifecycle",
        )
        rejected = activate_plugin(**command)
        return token, capture_record_preparation_intent(
            home=self.home,
            plugin_source_roots=(self.sources,),
            result=rejected,
            core_generation_id=str(uuid4()),
            actor_id=command["actor_id"],
            monitor_token_digest=hashlib.sha256(token.encode("ascii")).hexdigest(),
        )

    def test_cold_recovery_classifies_partial_ddl_and_already_committed_activation(self):
        from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
            inspect_preparation_recovery,
            preparation_runtime_ready,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaPreparationStopped

        _, intent = self.accept()
        args = dict(home=self.home, plugin_source_roots=(self.sources,), intent=intent)

        def stop_after_first(completed, total):
            if completed == 1:
                raise RecordSchemaPreparationStopped("Simulated user stop")

        with personal_storage_maintenance(self.home) as custody:
            self.assertEqual(inspect_preparation_recovery(**args, custody=custody), "resumable")
            self.assertTrue(
                preparation_runtime_ready(home=self.home, intent=intent, custody=custody)
            )
            with self.assertRaises(RecordSchemaPreparationStopped):
                execute_record_preparation_intent(
                    **args, custody=custody, progress=stop_after_first
                )
        with personal_storage_maintenance(self.home) as custody:
            self.assertFalse(
                preparation_runtime_ready(home=self.home, intent=intent, custody=custody)
            )
            self.assertEqual(inspect_preparation_recovery(**args, custody=custody), "resumable")
            result = execute_record_preparation_intent(
                **args, custody=custody, explicit_resume=True
            )
            self.assertTrue(result.activated)
        with personal_storage_maintenance(self.home) as custody:
            self.assertEqual(
                inspect_preparation_recovery(**args, custody=custody), "already_activated"
            )
            self.assertTrue(
                preparation_runtime_ready(home=self.home, intent=intent, custody=custody)
            )
        with self.storage.runtime_session(readonly=True) as session, session.read_snapshot():
            successes = session.events.list_events_by_type(
                event_types=("kernel.plugin.activation.succeeded",)
            )
            self.assertEqual(sum(e.payload["plugin_id"] == self.plugin_id for e in successes), 1)

    def test_superseded_equal_release_decision_and_changed_history_require_fresh_review(self):
        from dataclasses import replace
        from uuid import uuid4

        from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
            inspect_preparation_recovery,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaApprovalChanged

        _, first = self.accept()
        _, latest = self.accept()
        with personal_storage_maintenance(self.home) as custody:
            for stale in (first, replace(latest, storage_history_id=str(uuid4()))):
                with (
                    self.subTest(intent=stale.request_id),
                    self.assertRaises(RecordSchemaApprovalChanged),
                ):
                    inspect_preparation_recovery(
                        home=self.home,
                        plugin_source_roots=(self.sources,),
                        intent=stale,
                        custody=custody,
                    )
            self.assertEqual(
                inspect_preparation_recovery(
                    home=self.home,
                    plugin_source_roots=(self.sources,),
                    intent=latest,
                    custody=custody,
                ),
                "resumable",
            )

    def test_disable_then_enable_never_reopens_an_older_preparation(self):
        from branespace.app.services.extensions.management.lifecycle.commands import (
            disable_plugin,
            enable_plugin,
        )
        from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
            inspect_preparation_recovery,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaApprovalChanged

        _, original = self.accept()
        command = dict(
            home=self.home, plugin_id=self.plugin_id, command_origin=original.command_origin
        )
        disable_plugin(**command)
        enable_plugin(**command)
        with (
            personal_storage_maintenance(self.home) as custody,
            self.assertRaises(RecordSchemaApprovalChanged),
        ):
            inspect_preparation_recovery(
                home=self.home,
                plugin_source_roots=(self.sources,),
                intent=original,
                custody=custody,
            )

    def test_successful_reinstall_of_same_release_cannot_settle_older_preparation(self):
        from branespace.app.services.extensions.management.lifecycle.commands import (
            disable_plugin,
            enable_plugin,
            install_plugin,
            uninstall_plugin,
        )
        from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
            inspect_preparation_recovery,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaApprovalChanged

        _, original = self.accept()
        command = dict(
            home=self.home,
            plugin_id=self.plugin_id,
            command_origin=original.command_origin,
            actor_id=original.actor_id,
            plugin_source_roots=(self.sources,),
        )
        disable_plugin(**command)
        uninstall_plugin(**command)
        install_plugin(**command)
        enable_plugin(**command)
        _, fresh = self.accept()
        args = dict(home=self.home, plugin_source_roots=(self.sources,))
        with personal_storage_maintenance(self.home) as custody:
            self.assertTrue(
                execute_record_preparation_intent(**args, intent=fresh, custody=custody).activated
            )
            with self.assertRaises(RecordSchemaApprovalChanged):
                inspect_preparation_recovery(**args, intent=original, custody=custody)
            self.assertEqual(
                inspect_preparation_recovery(**args, intent=fresh, custody=custody),
                "already_activated",
            )

    def test_restarted_core_exposes_only_the_origin_bound_read_only_receipt(self):
        from branespace.app.server.features.extensions.plugin_management.preparation import (
            PreparationStatusReader,
        )
        from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
            retain_preparation,
            update_preparation,
        )

        token, intent = self.accept()
        origin, port = "http://127.0.0.1:6173", 17774
        retained = retain_preparation(self.home, intent, shell_origin=origin)
        update_preparation(self.home, retained, phase="stopped")
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(KernelStatus(checks=())),
                preparation_status_reader=PreparationStatusReader(self.home, origin, port),
            )
        )
        path = "/api/v1/plugins/record-preparation/status"
        headers = {
            "Origin": origin,
            "Branespace-Shell-Host": "127.0.0.1:6173",
            "Authorization": f"Bearer {token}",
        }
        with TestClient(
            app, base_url=f"http://127.0.0.1:{port}", client=("127.0.0.1", 43512)
        ) as client:
            for changed in (
                {"Origin": "http://127.0.0.1:6174"},
                {"Branespace-Shell-Host": "127.0.0.1:6174"},
                {"Authorization": "Bearer " + "z" * 43},
            ):
                rejected = client.post(path, headers={**headers, **changed})
                self.assertIn(rejected.status_code, (401, 404))
                self.assertNotIn(intent.request_id, rejected.text)
            response = client.post(path, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(
                response.json(),
                {
                    "request_id": intent.request_id,
                    "phase": "stopped",
                    "completed": None,
                    "total": None,
                    "stop_requested": False,
                    "attempt_id": None,
                    "resume_id": None,
                },
            )
            self.assertNotIn(token, response.text)
            self.assertEqual(client.post(path + "?token=ignored", headers=headers).status_code, 404)
            self.assertEqual(client.post(path, headers=headers, content=b"data").status_code, 400)
            self.assertIn(
                client.post(path.replace("status", "resume"), headers=headers).status_code,
                (404, 405),
            )

    def test_native_invitations_expire_rotate_and_cannot_cross_requests(self):
        from dataclasses import replace
        from unittest.mock import patch
        from uuid import uuid4

        from branespace.app.services.extensions.management.lifecycle import (
            preparation_claim as grants,
        )
        from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
            retain_preparation,
            update_preparation,
        )

        _, intent = self.accept()
        origin = "http://127.0.0.1:6173"
        self.assertIsNone(grants.native_preparation_launch(self.home, shell_origin=origin))
        record = retain_preparation(self.home, intent, shell_origin=origin)

        def fresh():
            return grants.native_preparation_launch(self.home, shell_origin=origin).split("=")[1]

        def exchange(token):
            return grants.exchange_native_preparation_claim(
                self.home, shell_origin=origin, token=token
            )

        first = fresh()
        second = fresh()
        self.assertIsNone(exchange(first))
        with patch.object(grants.time, "time", return_value=1):
            stale = fresh()
        self.assertIsNone(exchange(stale))
        self.assertIsNone(exchange(second))
        # This is an invitation file for the native browser launcher, never
        # the saved decision or the database's own migration journal.
        (self.home / "runs" / "plugin-record-preparation-open.json").write_bytes(b"{")
        self.assertIsNone(exchange(stale))
        abandoned = fresh()
        record = update_preparation(self.home, record, phase="stopped")
        self.assertIsNone(exchange(abandoned))
        previous_monitor = exchange(fresh())["monitor_token"]
        last = fresh()
        update_preparation(self.home, record, phase="completed")
        self.assertIsNone(grants.native_preparation_launch(self.home, shell_origin=origin))
        retain_preparation(self.home, replace(intent, request_id=str(uuid4())), shell_origin=origin)
        self.assertIsNone(exchange(last))
        self.assertIsNone(
            grants.read_preparation_status(self.home, token=previous_monitor, shell_origin=origin)
        )

    def test_native_invitation_can_show_terminal_status_when_core_wins_the_restart_race(self):
        from branespace.app.server.features.extensions.plugin_management.preparation import (
            PreparationStatusReader,
        )
        from branespace.app.services.extensions.management.lifecycle.preparation_claim import (
            native_preparation_launch,
        )
        from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
            retain_preparation,
            update_preparation,
        )

        _, intent = self.accept()
        origin, port = "http://127.0.0.1:6173", 17774
        record = retain_preparation(self.home, intent, shell_origin=origin)
        ticket = native_preparation_launch(self.home, shell_origin=origin).split("=")[1]
        reader = PreparationStatusReader(self.home, origin, port)
        self.assertIsNone(reader.claim(ticket))
        update_preparation(self.home, record, phase="completed")
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(KernelStatus(checks=())),
                preparation_status_reader=reader,
            )
        )
        headers = {
            "Origin": origin,
            "Branespace-Shell-Host": "127.0.0.1:6173",
            "Authorization": f"Bearer {ticket}",
        }
        prefix = "/api/v1/plugins/record-preparation/"
        with TestClient(
            app, base_url=f"http://127.0.0.1:{port}", client=("127.0.0.1", 43512)
        ) as client:
            self.assertEqual(
                client.post(
                    prefix + "claim", headers={**headers, "Origin": "http://other.invalid"}
                ).status_code,
                401,
            )
            reply = client.post(prefix + "claim", headers=headers)
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(reply.headers["Cache-Control"], "no-store")
            self.assertEqual(client.post(prefix + "claim", headers=headers).status_code, 404)
            headers["Authorization"] = "Bearer " + reply.json()["monitor_token"]
            state = client.post(prefix + "status", headers=headers).json()
            self.assertEqual(state["request_id"], intent.request_id)
            self.assertEqual(state["phase"], "completed")
            self.assertIsNone(state["resume_id"])
            self.assertIn(client.post(prefix + "resume", headers=headers).status_code, (404, 405))

    def test_durable_failure_explanation_is_closed_and_only_applies_to_its_attempt(self):
        from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
            load_preparation,
            retain_preparation,
            update_preparation,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        _, intent = self.accept()
        ready = retain_preparation(self.home, intent, shell_origin="http://127.0.0.1:6173")
        old = ready.to_payload()
        del old["reason"], old["runtime_ready"]
        path = self.home / "runs/plugin-record-preparation.json"
        path.write_text(json.dumps(old))
        self.assertEqual(load_preparation(self.home), ready)
        with self.assertRaises(RecordSchemaUnavailable):
            update_preparation(self.home, ready, phase="failed", reason="arbitrary secret text")
        with self.assertRaises(RecordSchemaUnavailable):
            update_preparation(self.home, ready, phase="stopped", reason="schema_unverified")
        failed = update_preparation(self.home, ready, phase="failed", reason="schema_unverified")
        self.assertEqual(load_preparation(self.home).reason, "schema_unverified")
        retry = update_preparation(self.home, failed, phase="preparing")
        self.assertIsNone(load_preparation(self.home).reason)
        failed = update_preparation(self.home, retry, phase="failed", reason="approval_changed")
        settled = update_preparation(self.home, failed, phase="failed", runtime_ready=True)
        self.assertEqual(settled.reason, "approval_changed")

    def test_lost_supervisor_preserves_exact_receipt_and_never_stores_bearer(self):
        from dataclasses import replace
        from uuid import uuid4

        from branespace.app.services.extensions.management.lifecycle.preparation_claim import (
            read_preparation_status,
        )
        from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
            load_preparation,
            retain_preparation,
            update_preparation,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        token, intent = self.accept()
        origin = "http://127.0.0.1:6173"
        record = retain_preparation(self.home, intent, shell_origin=origin)
        self.assertEqual(load_preparation(self.home), record)
        self.assertEqual(
            read_preparation_status(self.home, token=token, shell_origin=origin), record
        )
        self.assertIsNone(
            read_preparation_status(self.home, token=token, shell_origin="http://127.0.0.1:6174")
        )
        self.assertIsNone(read_preparation_status(self.home, token="x" * 43, shell_origin=origin))
        self.assertNotIn(token, (self.home / "runs/plugin-record-preparation.json").read_text())
        fresh = replace(intent, request_id=str(uuid4()), monitor_token_digest="f" * 64)
        with self.assertRaises(RecordSchemaUnavailable):
            retain_preparation(self.home, fresh, shell_origin=origin)
        paused = update_preparation(self.home, record, phase="stopped")
        with self.assertRaises(RecordSchemaUnavailable):
            update_preparation(self.home, record, phase="failed")
        self.assertEqual(load_preparation(self.home), paused)
        with self.assertRaises(RecordSchemaUnavailable):
            retain_preparation(self.home, fresh, shell_origin=origin)
        ready = update_preparation(self.home, paused, phase="stopped", runtime_ready=True)
        self.assertTrue(load_preparation(self.home).runtime_ready)
        with self.assertRaises(RecordSchemaUnavailable):
            update_preparation(self.home, ready, phase="preparing")
        new = retain_preparation(self.home, fresh, shell_origin=origin)
        self.assertEqual(load_preparation(self.home), new)
        self.assertIsNone(read_preparation_status(self.home, token=token, shell_origin=origin))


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
                request_id="daab7d08-508d-45b1-bbd0-1c1a7303bd7b",
                monitor_token="T" * 42 + "A",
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
