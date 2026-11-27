import hashlib
import http.client
import json
import os
import socket
import struct
import tempfile
import threading
import unittest
from contextlib import closing, nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.web_shell import core_child, supervisor
from branespace.app.runtime.web_shell import processes as native
from branespace.app.runtime.web_shell import protocol as subject
from branespace.app.server.application.web_shell_core_child import SupervisedRuntimeRolloverLatch
from branespace.app.server.features.extensions.plugin_management.preparation_monitor import (
    PreparationMonitor,
    serve_preparation_monitor,
)
from branespace.app.services.extensions.management.lifecycle import preparation_recovery
from branespace.app.services.extensions.management.lifecycle.record_handoff import (
    RecordPreparationIntent,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
    require_storage_maintenance,
)
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaApprovalChanged,
    RecordSchemaPreparationStopped,
    RecordSchemaUnavailable,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy


def intent():
    return RecordPreparationIntent(
        request_id="11111111-1111-4111-8111-111111111111",
        core_generation_id="22222222-2222-4222-8222-222222222222",
        command_origin="local.http",
        actor_id="local.node.operator",
        plugin_id="ai.branespace.fixture",
        version="1.0.0",
        manifest_digest="sha256:" + "a" * 64,
        runtime_artifact_revision=None,
        storage_binding_digest="b" * 64,
        monitor_token_digest="c" * 64,
        activation_failure_event_id="33333333-3333-4333-8333-333333333333",
        storage_history_id="44444444-4444-4444-8444-444444444444",
    )


class RecordPreparationNativeTests(unittest.TestCase):
    def child(self, channel, *, status=78):
        return SimpleNamespace(
            role="Core", process=Mock(poll=Mock(return_value=status)), record_preparation=channel
        )

    def test_private_frame_requires_settled_exit_and_is_consumed_once(self):
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        expected = intent()
        subject.send_record_preparation(left, expected)
        child = self.child(right)
        self.assertEqual(subject.receive_record_preparation(child), expected)
        self.assertIsNone(child.record_preparation)
        with self.assertRaises(subject.RecordPreparationHandoffUnavailable):
            subject.receive_record_preparation(child)

    def test_wrong_exit_cannot_consume_even_valid_frame(self):
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        subject.send_record_preparation(left, intent())
        child = self.child(right, status=75)
        with self.assertRaises(subject.RecordPreparationHandoffUnavailable):
            subject.receive_record_preparation(child)
        self.assertIs(child.record_preparation, right)

    def test_truncated_oversized_duplicate_and_trailing_frames_are_rejected(self):
        payload = json.dumps(intent().to_payload(), sort_keys=True, separators=(",", ":")).encode()
        cases = (
            struct.pack("!I", 4097),
            struct.pack("!I", len(payload)) + payload[:-1],
            struct.pack("!I", len(payload)) + payload + b"extra",
            struct.pack("!I", len(payload) + 7) + payload[:-1] + b',"x":1}',
        )
        for raw in cases:
            with self.subTest(raw_size=len(raw)):
                left, right = socket.socketpair()
                self.addCleanup(right.close)
                left.sendall(raw)
                left.close()
                with self.assertRaises(subject.RecordPreparationHandoffUnavailable):
                    subject.receive_record_preparation(self.child(right))

    def test_stage_is_single_flight_and_never_arms_before_finalizer(self):
        latch = SupervisedRuntimeRolloverLatch()
        barrier = threading.Barrier(4)
        results = []

        def stage():
            barrier.wait(timeout=2)
            results.append(latch.stage_record_preparation(intent()))

        threads = [threading.Thread(target=stage) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)
        self.assertEqual(results.count(True), 1)
        self.assertFalse(latch.armed)
        self.assertIsNone(latch.record_preparation)
        self.assertFalse(latch.request())
        self.assertFalse(latch.request_update_stop())
        self.assertFalse(latch.request_operator_restart())
        self.assertTrue(latch.request_record_preparation())
        self.assertFalse(latch.request_record_preparation())
        self.assertEqual(latch.record_preparation, intent())

    def test_prior_runtime_transition_prevents_staging(self):
        for method in ("request", "request_update_stop", "request_operator_restart"):
            with self.subTest(method=method):
                latch = SupervisedRuntimeRolloverLatch()
                self.assertTrue(getattr(latch, method)())
                self.assertFalse(latch.stage_record_preparation(intent()))
                self.assertFalse(latch.request_record_preparation())

    def test_core_publishes_intent_only_after_confirmed_graceful_settlement(self):
        for settled in (True, False):
            with self.subTest(settled=settled):
                observed, bridges = [], []
                args = SimpleNamespace(
                    home=Path("/unused"),
                    listen_fd=10,
                    control_fd=11,
                    record_preparation_fd=12,
                    shell_port=5173,
                    ready_fd=13,
                    parent_death_fd=14,
                    plugin_source_root=[],
                    installation_id="installation",
                    supervisor_lifetime_id="lifetime",
                    issue_initial_pairing=False,
                    listener_already_active=False,
                    development_foundation=False,
                )
                listener = Mock()
                listener.getsockname.return_value = ("127.0.0.1", 8774)
                app = SimpleNamespace(
                    state=SimpleNamespace(update_preparation=Mock(), begin_request_drain=Mock())
                )

                def create_app(*, bridges=bridges, app=app, **kwargs):
                    bridges.append(kwargs["record_preparation"])
                    return app

                def serve(*, bridges=bridges, observed=observed, settled=settled, **kwargs):
                    bridge = bridges[0]
                    self.assertTrue(bridge._stage(intent()))
                    self.assertFalse(kwargs["runtime_rollover_requested"]())
                    self.assertTrue(bridge._request())
                    observed.append("settled" if settled else "incomplete")
                    return settled

                with (
                    patch.object(
                        core_child, "_adopt_bound_loopback_listener", return_value=listener
                    ),
                    patch.object(
                        core_child, "_adopt_core_control_socket", side_effect=[Mock(), Mock()]
                    ),
                    patch.object(core_child, "_require_supervision_pipe"),
                    patch.object(core_child, "start_parent_death_watcher"),
                    patch.object(core_child, "_start_core_control_server", return_value=Mock()),
                    patch.object(core_child, "_close_quietly"),
                    patch(
                        "branespace.app.server.application.main.create_server_app",
                        side_effect=create_app,
                    ),
                    patch.object(core_child, "_serve_core_child", side_effect=serve),
                    patch.object(
                        core_child,
                        "send_record_preparation",
                        side_effect=lambda *_, observed=observed: observed.append("sent"),
                    ) as send,
                ):
                    status = core_child._run_admitted_core_child(args)
                self.assertEqual(status, 78 if settled else 0)
                self.assertEqual(send.call_count, int(settled))
                self.assertEqual(observed, ["settled", "sent"] if settled else ["incomplete"])

    def installed_session(self):
        core = self.child(None)
        shell = SimpleNamespace(role="Shell", process=Mock(poll=Mock(return_value=0)))
        session = object.__new__(supervisor.WebShellSession)
        session._closed = False
        session._shutdown_requested = threading.Event()
        session._update_shutdown = None
        session._children = [core, shell]
        session._lock = threading.Lock()
        session._lifecycle_lock = threading.Lock()
        session._native_storage_custody = object()
        session._spec = SimpleNamespace(app_home=Path("/unused"), plugin_source_roots=())
        session._materialized = session._release = object()
        session._shell_listener = session._core_listener = Mock()
        session._core_listener.getsockname.return_value = ("127.0.0.1", 41123)
        session._shell_origin = "http://127.0.0.1:41124"
        return session, core, shell

    def test_installed_handoff_settles_whole_pair_then_prepares_and_restarts_once(self):
        session, core, shell = self.installed_session()
        observed = []
        with (
            patch.object(supervisor, "receive_record_preparation", return_value=intent()),
            patch.object(
                supervisor, "_shutdown_children", side_effect=lambda _: observed.append("settled")
            ) as settle,
            patch.object(supervisor, "_start_shell_proxy", return_value=Mock()) as proxy,
            patch.object(
                supervisor,
                "complete_record_preparation",
                side_effect=lambda **_: observed.append("prepared"),
            ) as complete,
            patch.object(
                supervisor.WebShellSession,
                "_restart_children_with_custody",
                side_effect=lambda **_: observed.append("restarted") or True,
            ) as restart,
        ):
            self.assertTrue(session._finish_record_preparation(core))
            self.assertFalse(session._finish_record_preparation(core))
        self.assertEqual(observed, ["settled", "prepared", "restarted"])
        settle.assert_called_once_with([core, shell])
        complete.assert_called_once()
        proxy.assert_called_once()
        restart.assert_called_once_with(consume_restart_budget=False)

    def test_installed_failure_never_restarts_or_replays_preparation(self):
        session, core, _ = self.installed_session()
        with (
            patch.object(supervisor, "receive_record_preparation", return_value=intent()),
            patch.object(supervisor, "_shutdown_children"),
            patch.object(supervisor, "_start_shell_proxy", return_value=Mock()),
            patch.object(
                supervisor, "complete_record_preparation", side_effect=RuntimeError
            ) as complete,
            patch.object(supervisor.WebShellSession, "_restart_children_with_custody") as restart,
        ):
            self.assertFalse(session._finish_record_preparation(core))
            self.assertFalse(session._finish_record_preparation(core))
        complete.assert_called_once()
        restart.assert_not_called()

    def test_installed_shutdown_during_parked_recovery_exits_cleanly(self):
        session, _, _ = self.installed_session()

        def shutdown(**_):
            session._shutdown_requested.set()
            raise RecordSchemaPreparationStopped

        with (
            patch.object(supervisor, "receive_record_preparation", return_value=intent()),
            patch.object(supervisor, "_shutdown_children"),
            patch.object(supervisor, "_start_shell_proxy", return_value=Mock()),
            patch.object(supervisor, "complete_record_preparation", side_effect=shutdown),
            patch.object(supervisor.WebShellSession, "_restart_children_with_custody") as restart,
        ):
            self.assertEqual(session.wait(), 0)
        restart.assert_not_called()

    def test_installed_incomplete_settlement_never_accesses_owner(self):
        session, core, _ = self.installed_session()
        with (
            patch.object(supervisor, "receive_record_preparation", return_value=intent()),
            patch.object(supervisor, "_shutdown_children", side_effect=RuntimeError),
            patch.object(supervisor, "complete_record_preparation") as complete,
            patch.object(supervisor.WebShellSession, "_restart_children_with_custody") as restart,
        ):
            self.assertFalse(session._finish_record_preparation(core))
        complete.assert_not_called()
        restart.assert_not_called()

    @unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "same-user POSIX custody")
    def test_same_custody_can_prepare_two_generations_and_returns_to_shared_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory).resolve())
            with personal_storage_runtime(home) as runtime:
                for _ in range(2):
                    with runtime.maintenance_after_settlement() as custody:
                        require_storage_maintenance(custody, home)
                        with (
                            self.assertRaises(CoreStorageUnavailable),
                            personal_storage_runtime(home),
                        ):
                            pass
                    with personal_storage_runtime(home):
                        pass
            with personal_storage_maintenance(home):
                pass

    @unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "same-user POSIX custody")
    def test_failure_retains_exclusive_custody_until_launch_closes(self):
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory).resolve())
            with personal_storage_runtime(home) as runtime:
                with (
                    self.assertRaisesRegex(RuntimeError, "fixture failure"),
                    runtime.maintenance_after_settlement(),
                ):
                    raise RuntimeError("fixture failure")
                with self.assertRaises(CoreStorageUnavailable), personal_storage_runtime(home):
                    pass
            with personal_storage_maintenance(home):
                pass

    @unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "same-user POSIX custody")
    def test_other_runtime_blocks_execution_before_owner_access(self):
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory).resolve())
            with (
                personal_storage_runtime(home) as runtime,
                personal_storage_runtime(home),
                patch(
                    "branespace.app.services.extensions.management.lifecycle.record_handoff.execute_record_preparation_intent"
                ) as execute,
                patch(
                    "branespace.app.server.features.extensions.plugin_management.preparation_monitor.serve_preparation_monitor",
                    return_value=nullcontext(),
                ),
            ):
                with self.assertRaises(CoreStorageUnavailable):
                    native.complete_record_preparation(
                        home=home,
                        plugin_source_roots=(),
                        intent=intent(),
                        storage_custody=runtime,
                        listener=object(),
                        shell_origin="http://127.0.0.1:41124",
                        is_alive=lambda: False,
                    )
                execute.assert_not_called()


class PreparationMonitorTests(unittest.TestCase):
    shell_origin = "http://127.0.0.1:41124"

    @unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "same-user POSIX custody")
    def test_busy_storage_keeps_explicit_resume_available_without_entering_ddl(self):
        from contextlib import ExitStack

        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory).resolve())
            captured = intent()
            with ExitStack() as second, personal_storage_runtime(home) as runtime:
                second.enter_context(personal_storage_runtime(home))
                attempts = []

                def release_busy_owner(monitor):
                    status = monitor.action("status")
                    self.assertEqual(status["phase"], "failed")
                    self.assertEqual(status["reason"], "storage_unavailable")
                    self.assertEqual(attempts, [])
                    second.close()
                    self.assertEqual(
                        monitor.action("resume", status["resume_id"])["phase"], "checking"
                    )
                    return True

                with (
                    patch(
                        "branespace.app.server.features.extensions.plugin_management.preparation_monitor.serve_preparation_monitor",
                        return_value=nullcontext(),
                    ),
                    patch.object(PreparationMonitor, "wait_for_resume", release_busy_owner),
                    patch.object(
                        preparation_recovery,
                        "inspect_preparation_recovery",
                        return_value="resumable",
                    ),
                    patch(
                        "branespace.app.services.extensions.management.lifecycle.record_handoff.execute_record_preparation_intent",
                        side_effect=lambda **kwargs: attempts.append(kwargs["explicit_resume"]),
                    ),
                ):
                    result = native.complete_record_preparation(
                        home=home,
                        plugin_source_roots=(),
                        intent=captured,
                        storage_custody=runtime,
                        listener=object(),
                        shell_origin=self.shell_origin,
                        is_alive=lambda: True,
                    )
                self.assertEqual(result, "completed")
                self.assertEqual(attempts, [True])

    def test_fresh_browser_needs_native_open_before_it_can_control_one_parked_update(self):
        import secrets
        from urllib.parse import parse_qs, urlsplit

        from fastapi.testclient import TestClient

        from branespace.app.services.extensions.management.lifecycle.preparation_claim import (
            native_preparation_launch,
        )
        from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
            retain_preparation,
            update_preparation,
        )
        from branespace.surfaces.http.features.extensions.plugin_management.preparation_monitor import (
            MONITOR_PREFIX,
            create_preparation_monitor_app,
        )

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())).resolve())
        primary = secrets.token_urlsafe(32)
        original = replace(
            intent(), monitor_token_digest=hashlib.sha256(primary.encode()).hexdigest()
        )
        origin, listener = "http://127.0.0.1:6173", "127.0.0.1:17774"
        saved = retain_preparation(home, original, shell_origin=origin)
        update_preparation(home, saved, phase="stopped")
        urls = []
        monitor = PreparationMonitor(
            original,
            is_alive=lambda: True,
            home=home,
            shell_origin=origin,
            recovery_launch_sink=urls.append,
        )
        monitor.settled("stopped", can_resume=True)
        monitor.settled("stopped", can_resume=True)
        self.assertEqual(len(urls), 1)
        path = urlsplit(urls[0])
        self.assertEqual((path.path, path.query), ("/plugin-update-recovery", ""))
        invitation = parse_qs(path.fragment)["branespace_update_recovery"][0]
        self.assertIsNone(native_preparation_launch(home, shell_origin="http://127.0.0.1:2"))
        application = create_preparation_monitor_app(
            listener_host=listener,
            shell_origin=origin,
            authorize=monitor.authorize,
            action=monitor.action,
            claim=monitor.claim,
        )
        client = TestClient(application, base_url=f"http://{listener}", client=("127.0.0.1", 43512))
        self.addCleanup(client.close)

        def post(action, token, **headers):
            return client.post(
                MONITOR_PREFIX + action,
                headers={
                    "Origin": origin,
                    "Branespace-Shell-Host": urlsplit(origin).netloc,
                    "Authorization": f"Bearer {token}",
                    **headers,
                },
            )

        self.assertEqual(post("claim", primary).status_code, 404)
        self.assertEqual(post("status", invitation).status_code, 401)
        self.assertEqual(post("claim", invitation, Origin="http://other.invalid").status_code, 401)
        self.assertEqual(post("claim?x=1", invitation).status_code, 404)
        reply = post("claim", invitation)
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.headers["Cache-Control"], "no-store")
        result = reply.json()
        monitor_token = result.pop("monitor_token")
        self.assertEqual(
            result,
            {
                "request_id": original.request_id,
                "plugin_id": original.plugin_id,
                "version": original.version,
            },
        )
        self.assertEqual(post("claim", invitation).status_code, 404)
        self.assertEqual(post("claim", monitor_token).status_code, 404)
        state = post("status", monitor_token).json()
        self.assertEqual(state["phase"], "stopped")
        self.assertEqual(post("status", primary).json(), state)
        self.assertEqual(post("resume", monitor_token).status_code, 409)
        self.assertEqual(
            post("resume", monitor_token, **{"Idempotency-Key": state["resume_id"]}).json()[
                "phase"
            ],
            "checking",
        )
        for private_file in (home / "runs").glob("plugin-record-preparation*.json"):
            private = private_file.read_text()
            for token in (invitation, primary, monitor_token):
                self.assertNotIn(token, private)

    def test_retained_socket_serves_only_scoped_control_and_preserves_browser_hold(self):
        token = "A" * 43
        captured = replace(
            intent(), monitor_token_digest=hashlib.sha256(token.encode()).hexdigest()
        )
        monitor = PreparationMonitor(captured, is_alive=lambda: True)
        listener = self.enterContext(socket.socket())
        listener.bind(("127.0.0.1", 0))
        host, port = listener.getsockname()
        headers = {
            "Origin": self.shell_origin,
            "Branespace-Shell-Host": self.shell_origin.removeprefix("http://"),
            "Authorization": "Bearer " + token,
        }

        def post(action, *, extra=None, body=None):
            with closing(http.client.HTTPConnection(host, port, timeout=3)) as conn:
                conn.request(
                    "POST",
                    "/api/v1/plugins/record-preparation/" + action,
                    headers={**headers, **(extra or {})},
                    body=body,
                )
                response = conn.getresponse()
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                raw = response.read()
                return response.status, json.loads(raw) if raw else {}

        with serve_preparation_monitor(listener, self.shell_origin, monitor):
            monitor.progress(2, 4)
            status, state = post("status")
            self.assertEqual((status, state["completed"], state["total"]), (200, 2, 4))
            self.assertEqual(state["request_id"], captured.request_id)
            self.assertIsNone(state["resume_id"])
            attempt = state["attempt_id"]
            for invalid in (
                {"Host": "localhost"},
                {"Origin": "http://127.0.0.1:2"},
                {"Branespace-Shell-Host": "other"},
                {"Authorization": "Bearer " + "B" * 43},
            ):
                with self.subTest(headers=tuple(invalid)):
                    self.assertEqual(
                        post("stop", extra={**invalid, "Idempotency-Key": attempt})[0], 401
                    )
            self.assertEqual(post("stop", body="{}")[0], 400)
            self.assertEqual(post("status?probe=1")[0], 404)
            self.assertEqual(post("stop")[0], 409)
            self.assertEqual(post("stop", extra={"Idempotency-Key": "stale"})[0], 409)
            self.assertFalse(post("status")[1]["stop_requested"])
            self.assertTrue(post("stop", extra={"Idempotency-Key": attempt})[1]["stop_requested"])
            with self.assertRaises(RecordSchemaPreparationStopped):
                monitor.phase_changed("activating")
            with closing(http.client.HTTPConnection(host, port, timeout=3)) as conn:
                conn.request("GET", "/api/v2/shell/browser-bindings/renew")
                response = conn.getresponse()
                self.assertEqual(response.status, 502)
                self.assertEqual(response.getheader("Content-Type"), "text/plain; charset=utf-8")
                self.assertEqual(response.read(), b"Core is unavailable.")
        self.assertEqual(listener.getsockname(), (host, port))

    def test_late_stop_and_duplicate_resume_cannot_affect_a_later_attempt(self):
        monitor = PreparationMonitor(intent(), is_alive=lambda: True)
        first = monitor.action("status")["attempt_id"]
        monitor.phase_changed("activating")
        self.assertIsNone(monitor.action("stop", first))
        monitor.settled("failed", can_resume=True, reason="approval_changed")
        recovery = monitor.action("status")["resume_id"]
        current = monitor.action("resume", recovery)
        self.assertEqual(current["phase"], "checking")
        self.assertNotIn("reason", current)
        self.assertNotEqual(current["attempt_id"], first)
        self.assertTrue(monitor.wait_for_resume())
        self.assertIsNone(monitor.action("stop", first))
        monitor.settled("stopped", can_resume=True)
        self.assertIsNone(monitor.action("resume", recovery))

    def test_failed_preflight_reports_an_actionable_reason_without_duplicate_sql_or_ddl(self):
        for error, reason, safe in (
            (RecordSchemaApprovalChanged, "approval_changed", True),
            (CoreStorageUnavailable, "storage_unavailable", False),
            (TransactionAdmissionBusy, "storage_unavailable", False),
            (RecordSchemaUnavailable, "schema_unverified", False),
        ):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as directory:
                home = ensure_home(Path(directory).resolve())
                original = intent()
                held = preparation_recovery.retain_preparation(
                    home, original, shell_origin=self.shell_origin
                )
                monitor = PreparationMonitor(original, is_alive=lambda: True)
                with (
                    patch.object(
                        preparation_recovery,
                        "inspect_preparation_recovery",
                        side_effect=error("private database detail"),
                    ) as inspect,
                    patch.object(
                        preparation_recovery, "preparation_runtime_ready", return_value=safe
                    ),
                    patch.object(monitor, "wait_for_resume", return_value=False),
                    patch(
                        "branespace.app.services.extensions.management.lifecycle.record_handoff.execute_record_preparation_intent"
                    ) as execute,
                    nullcontext() if safe else self.assertRaises(RecordSchemaPreparationStopped),
                ):
                    result = native._run_monitored_preparation(
                        home, (), held, monitor, object(), recovered=False, explicit_resume=True
                    )
                    self.assertEqual(result, "failed")
                inspect.assert_called_once()
                execute.assert_not_called()
                state = monitor.action("status")
                self.assertEqual((state["phase"], state["reason"]), ("failed", reason))
                self.assertEqual(state["resume_id"] is None, safe)
                self.assertNotIn("private database detail", str(state))
                retained = preparation_recovery.load_preparation(home)
                self.assertEqual((retained.runtime_ready, retained.reason), (safe, reason))

    def test_explicit_resume_rechecks_the_original_attempt_and_cannot_repeat_ddl(self):
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory).resolve())
            original = intent()
            held = preparation_recovery.retain_preparation(
                home, original, shell_origin=self.shell_origin
            )
            monitor = PreparationMonitor(original, is_alive=lambda: True)
            attempts = []

            def run(**arguments):
                attempts.append(arguments["explicit_resume"])
                arguments["phase_changed"]("preparing")
                arguments["progress"](0, 3)
                if len(attempts) == 1:
                    attempt = monitor.action("status")["attempt_id"]
                    monitor.action("stop", attempt)
                arguments["progress"](1, 3)
                arguments["phase_changed"]("activating")

            def resume():
                state = monitor.action("status")
                self.assertEqual((state["phase"], state["completed"]), ("stopped", None))
                self.assertIsNone(monitor.action("resume", "stale"))
                self.assertEqual(monitor.action("resume", state["resume_id"])["phase"], "checking")
                return True

            with (
                patch(
                    "branespace.app.services.extensions.management.lifecycle.record_handoff.execute_record_preparation_intent",
                    side_effect=run,
                ),
                patch.object(
                    preparation_recovery, "inspect_preparation_recovery", return_value="resumable"
                ) as inspect,
                patch.object(preparation_recovery, "preparation_runtime_ready", return_value=False),
                patch.object(monitor, "wait_for_resume", side_effect=resume),
            ):
                result = native._run_monitored_preparation(
                    home, (), held, monitor, object(), recovered=False
                )
            self.assertEqual(attempts, [False, True])
            self.assertEqual(inspect.call_count, 2)
            self.assertEqual(result, "completed")
            self.assertEqual(preparation_recovery.load_preparation(home).phase, "completed")

    def test_cold_supervisor_classifies_interruption_without_dispatching(self):
        for previous, decision, safe, expected in (
            ("preparing", "resumable", True, "stopped"),
            ("activating", "already_activated", True, "completed"),
            ("activating", "resumable", True, "failed"),
        ):
            with (
                self.subTest(previous=previous, decision=decision),
                tempfile.TemporaryDirectory() as directory,
            ):
                home = ensure_home(Path(directory).resolve())
                original = intent()
                held = preparation_recovery.retain_preparation(
                    home, original, shell_origin=self.shell_origin
                )
                held = preparation_recovery.update_preparation(home, held, phase=previous)
                monitor = PreparationMonitor(original, is_alive=lambda: True)
                with (
                    patch(
                        "branespace.app.services.extensions.management.lifecycle.record_handoff.execute_record_preparation_intent"
                    ) as execute,
                    patch.object(
                        preparation_recovery, "inspect_preparation_recovery", return_value=decision
                    ),
                    patch.object(
                        preparation_recovery, "preparation_runtime_ready", return_value=safe
                    ),
                ):
                    result = native._run_monitored_preparation(
                        home, (), held, monitor, object(), recovered=True
                    )
                execute.assert_not_called()
                self.assertEqual(result, expected)
                self.assertIsNone(monitor.action("status")["resume_id"])
                self.assertIsNone(native.pending_record_preparation(home))


if __name__ == "__main__":
    unittest.main()
