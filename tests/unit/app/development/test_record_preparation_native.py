import json
import os
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.web_shell import core_child, supervisor
from branespace.app.runtime.web_shell import processes as native
from branespace.app.runtime.web_shell import protocol as subject
from branespace.app.server.application.web_shell_core_child import SupervisedRuntimeRolloverLatch
from branespace.app.services.extensions.management.lifecycle.record_handoff import (
    RecordPreparationIntent,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
    require_storage_maintenance,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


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
        return session, core, shell

    def test_installed_handoff_settles_whole_pair_then_prepares_and_restarts_once(self):
        session, core, shell = self.installed_session()
        observed = []
        with (
            patch.object(supervisor, "receive_record_preparation", return_value=intent()),
            patch.object(
                supervisor, "_shutdown_children", side_effect=lambda _: observed.append("settled")
            ) as settle,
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
        restart.assert_called_once_with(consume_restart_budget=False)

    def test_installed_failure_never_restarts_or_replays_preparation(self):
        session, core, _ = self.installed_session()
        with (
            patch.object(supervisor, "receive_record_preparation", return_value=intent()),
            patch.object(supervisor, "_shutdown_children"),
            patch.object(
                supervisor, "complete_record_preparation", side_effect=RuntimeError
            ) as complete,
            patch.object(supervisor.WebShellSession, "_restart_children_with_custody") as restart,
        ):
            self.assertFalse(session._finish_record_preparation(core))
            self.assertFalse(session._finish_record_preparation(core))
        complete.assert_called_once()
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
            ):
                with self.assertRaises(CoreStorageUnavailable):
                    native.complete_record_preparation(
                        home=home, plugin_source_roots=(), intent=intent(), storage_custody=runtime
                    )
                execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
