from __future__ import annotations

import os
import socket
import tempfile
import threading
import unittest
from collections import deque
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from branespace.app.runtime.web_shell.control import (
    WebShellControlRequest,
    request_installed_runtime_control,
)
from branespace.app.runtime.web_shell.protocol import TrustedWebShellLaunch, WebShellCoreReadyV2
from branespace.app.runtime.web_shell.release_custody import MaterializedWebShell
from branespace.app.runtime.web_shell.supervisor import (
    WEB_SHELL_CHILD_RESTART_LIMIT,
    WEB_SHELL_CHILD_RESTART_WINDOW_SECONDS,
    WebShellLaunchError,
    WebShellRuntimeAlreadyActiveError,
    WebShellSession,
    _acquire_installed_runtime_lock,
    start_web_shell,
)
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.unit.app.runtime.web_shell_supervisor_fixtures import (
    _FakeControlListener,
    _FakeListener,
    _sleeping_child,
    _spec,
)


class WebShellSupervisorRestartSafetyTests(unittest.TestCase):
    def test_windows_core_control_requires_an_established_loopback_stream(self):
        from types import SimpleNamespace

        from branespace.app.runtime.web_shell import core_child

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            with socket.create_connection(listener.getsockname(), timeout=2) as parent:
                peer, _ = listener.accept()
                with patch.object(core_child, "os", SimpleNamespace(name="nt")):
                    channel = core_child._adopt_core_control_socket(peer.detach())
                with channel:
                    self.assertFalse(channel.get_inheritable())
                    channel.settimeout(2)
                    parent.sendall(b"control")
                    self.assertEqual(channel.recv(7), b"control")

        for accepting in (False, True):
            with self.subTest(accepting=accepting), socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                if accepting:
                    listener.listen(1)
                with (
                    patch.object(core_child, "os", SimpleNamespace(name="nt")),
                    self.assertRaises(core_child.WebShellCoreChildError),
                ):
                    core_child._adopt_core_control_socket(listener.detach())

    def test_windows_settlement_waits_for_liveness_exit_then_kills_only_retained_child(self):
        import subprocess
        from types import SimpleNamespace

        from branespace.app.runtime.web_shell import processes

        for timeout in (False, True):
            with self.subTest(timeout=timeout):
                child = Mock(role="Core")
                child.process.poll.return_value = None
                if timeout:
                    child.process.wait.side_effect = [subprocess.TimeoutExpired("fixture", 0.1), 1]
                with (
                    patch.object(processes, "os", SimpleNamespace(name="nt")),
                    patch.object(processes, "_signal_group") as signal_group,
                ):
                    processes._settle_child(child, grace_seconds=0.1)
                signal_group.assert_not_called()
                self.assertEqual(child.process.kill.call_count, int(timeout))
                self.assertEqual(child.process.wait.call_args_list[0].kwargs, {"timeout": 0.1})

    def test_bounded_restart_reuses_both_retained_listeners_without_pairing(self) -> None:
        shell_origin = "http://127.0.0.1:49152"
        core_origin = "http://127.0.0.1:49153"
        lifetime_id = "10000000-0000-4000-8000-000000000009"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            materialized_root = root / "materialized"
            materialized_root.mkdir()
            runtime_parent = root / "runtime"
            runtime_parent.mkdir()
            initial_core = _sleeping_child("Core")
            initial_shell = _sleeping_child("Shell")
            restarted_core = _sleeping_child("Core")
            restarted_shell = _sleeping_child("Shell")
            shell_listener = _FakeListener(49152)
            core_listener = _FakeListener(49153)
            spec = _spec(root)
            runtime_lock = self.enterContext(_acquire_installed_runtime_lock(spec.app_home))
            storage_runtime_gate = personal_storage_runtime(spec.app_home)
            storage_runtime_gate.__enter__()
            session = WebShellSession(
                children=[initial_core, initial_shell],
                materialized=MaterializedWebShell(root=materialized_root),
                runtime_parent=runtime_parent,
                core_listener=core_listener,
                shell_listener=shell_listener,
                runtime_lock=runtime_lock,
                control_listener=_FakeControlListener(),
                shell_origin=shell_origin,
                spec=spec,
                release=Mock(),
                installation_id="10000000-0000-4000-8000-000000000001",
                supervisor_lifetime_id=lifetime_id,
                storage_runtime_gate=storage_runtime_gate,
            )

            def spawn_replacement(**_kwargs):
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    personal_storage_maintenance(spec.app_home),
                ):
                    self.fail("maintenance entered between installed Core generations")
                return restarted_core, 1001

            try:
                with (
                    patch(
                        "branespace.app.runtime.web_shell.supervisor._spawn_core",
                        side_effect=spawn_replacement,
                    ) as spawn_core,
                    patch(
                        "branespace.app.runtime.web_shell.supervisor.receive_core_ready_v2_frame",
                        return_value=WebShellCoreReadyV2(
                            core_origin=core_origin,
                            initial_trusted_launch=None,
                        ),
                    ),
                    patch(
                        "branespace.app.runtime.web_shell.supervisor._spawn_shell",
                        return_value=(restarted_shell, 1002),
                    ) as spawn_shell,
                    patch("branespace.app.runtime.web_shell.supervisor.receive_shell_ready_frame"),
                    patch("branespace.app.runtime.web_shell.supervisor._probe_shell"),
                    patch(
                        "branespace.app.runtime.web_shell.processes.CORE_SHUTDOWN_SECONDS",
                        0.1,
                    ),
                    patch(
                        "branespace.app.runtime.web_shell.processes.WEB_SHELL_SHUTDOWN_SECONDS",
                        0.1,
                    ),
                ):
                    self.assertTrue(session._restart_children())

                self.assertIs(spawn_core.call_args.kwargs["listener"], core_listener)
                self.assertTrue(spawn_core.call_args.kwargs["listener_already_active"])
                self.assertFalse(spawn_core.call_args.kwargs["issue_initial_pairing"])
                self.assertEqual(
                    spawn_core.call_args.kwargs["supervisor_lifetime_id"],
                    lifetime_id,
                )
                self.assertIs(spawn_shell.call_args.kwargs["listener"], shell_listener)
                self.assertTrue(spawn_shell.call_args.kwargs["listener_already_active"])
            finally:
                with (
                    patch(
                        "branespace.app.runtime.web_shell.processes.CORE_SHUTDOWN_SECONDS",
                        0.1,
                    ),
                    patch(
                        "branespace.app.runtime.web_shell.processes.WEB_SHELL_SHUTDOWN_SECONDS",
                        0.1,
                    ),
                ):
                    session.stop()
            with personal_storage_maintenance(spec.app_home):
                pass

    def test_keyboard_interrupt_during_restart_cleans_custody_and_propagates(self) -> None:
        old_core = Mock(role="Core")
        new_core = Mock(role="Core")
        session = _restart_session([old_core])

        with (
            patch("branespace.app.runtime.web_shell.supervisor._shutdown_children") as shutdown,
            patch(
                "branespace.app.runtime.web_shell.supervisor._spawn_core",
                return_value=(new_core, 1001),
            ) as spawn_core,
            patch(
                "branespace.app.runtime.web_shell.supervisor.receive_core_ready_v2_frame",
                side_effect=KeyboardInterrupt,
            ),
            patch("branespace.app.runtime.web_shell.supervisor._spawn_shell") as spawn_shell,
            self.assertRaises(KeyboardInterrupt),
        ):
            session._restart_children_until_ready(
                exempt_first_attempt_from_budget=True,
            )

        self.assertEqual(
            [call.args[0] for call in shutdown.call_args_list],
            [[old_core], [new_core]],
        )
        spawn_core.assert_called_once()
        spawn_shell.assert_not_called()
        self.assertEqual(session._children, [])

    def test_stop_reclaims_old_custody_after_concurrent_restart_cleanup_failure(
        self,
    ) -> None:
        old_core = Mock(role="Core")
        session = _restart_session([old_core])
        cleanup_started = threading.Event()
        release_cleanup = threading.Event()
        shutdown_calls: list[list[object]] = []
        restart_results: list[bool] = []
        stop_errors: list[BaseException] = []

        def shutdown(children: list[object]) -> None:
            shutdown_calls.append(list(children))
            if len(shutdown_calls) == 1:
                cleanup_started.set()
                release_cleanup.wait(timeout=2.0)
                raise WebShellLaunchError("old cleanup incomplete")

        restart_thread = threading.Thread(
            target=lambda: restart_results.append(
                session._restart_children_until_ready(
                    exempt_first_attempt_from_budget=True,
                )
            )
        )

        def stop() -> None:
            try:
                session.stop()
            except BaseException as exc:  # pragma: no cover - asserted below
                stop_errors.append(exc)

        stop_thread = threading.Thread(target=stop)
        with (
            patch(
                "branespace.app.runtime.web_shell.supervisor._shutdown_children",
                side_effect=shutdown,
            ),
            patch("branespace.app.runtime.web_shell.supervisor._spawn_core") as spawn_core,
            patch("branespace.app.runtime.web_shell.processes._close_quietly") as close,
            patch("branespace.app.runtime.web_shell.supervisor.os.chmod") as chmod,
            patch("branespace.app.runtime.web_shell.supervisor.os.rmdir") as rmdir,
        ):
            restart_thread.start()
            self.assertTrue(cleanup_started.wait(timeout=1.0))
            stop_thread.start()
            self.assertTrue(session._shutdown_requested.wait(timeout=1.0))
            self.assertTrue(stop_thread.is_alive())
            release_cleanup.set()
            restart_thread.join(timeout=2.0)
            stop_thread.join(timeout=2.0)

        self.assertFalse(restart_thread.is_alive())
        self.assertFalse(stop_thread.is_alive())
        self.assertEqual(restart_results, [False])
        self.assertEqual(stop_errors, [])
        self.assertEqual(shutdown_calls, [[old_core], [old_core]])
        spawn_core.assert_not_called()
        self.assertTrue(session._closed)
        self.assertEqual(session._children, [])
        session._control_listener.close.assert_called_once_with()
        session._control_thread.join.assert_called_once_with(timeout=1.0)
        session._core_listener.close.assert_called_once_with()
        session._shell_listener.close.assert_called_once_with()
        session._materialized.close.assert_called_once_with()
        session._runtime_lock.close.assert_called_once_with()
        close.assert_not_called()
        chmod.assert_called_once_with(session._runtime_parent, 0o700)
        rmdir.assert_called_once_with(session._runtime_parent)

    def test_stop_reclaims_new_custody_after_concurrent_restart_cleanup_failure(
        self,
    ) -> None:
        old_core = Mock(role="Core")
        new_core = Mock(role="Core")
        session = _restart_session([old_core])
        readiness_started = threading.Event()
        release_readiness = threading.Event()
        shutdown_calls: list[list[object]] = []
        restart_results: list[bool] = []
        stop_errors: list[BaseException] = []

        def shutdown(children: list[object]) -> None:
            shutdown_calls.append(list(children))
            if len(shutdown_calls) == 2:
                raise WebShellLaunchError("new cleanup incomplete")

        def receive_ready(*_args: object, **_kwargs: object) -> WebShellCoreReadyV2:
            readiness_started.set()
            release_readiness.wait(timeout=2.0)
            return WebShellCoreReadyV2(
                core_origin="http://127.0.0.1:49153",
                initial_trusted_launch=None,
            )

        restart_thread = threading.Thread(
            target=lambda: restart_results.append(
                session._restart_children_until_ready(
                    exempt_first_attempt_from_budget=True,
                )
            )
        )

        def stop() -> None:
            try:
                session.stop()
            except BaseException as exc:  # pragma: no cover - asserted below
                stop_errors.append(exc)

        stop_thread = threading.Thread(target=stop)
        with (
            patch(
                "branespace.app.runtime.web_shell.supervisor._shutdown_children",
                side_effect=shutdown,
            ),
            patch(
                "branespace.app.runtime.web_shell.supervisor._spawn_core",
                return_value=(new_core, 1001),
            ) as spawn_core,
            patch(
                "branespace.app.runtime.web_shell.supervisor.receive_core_ready_v2_frame",
                side_effect=receive_ready,
            ),
            patch("branespace.app.runtime.web_shell.supervisor._spawn_shell") as spawn_shell,
            patch("branespace.app.runtime.web_shell.processes._close_quietly") as close,
            patch("branespace.app.runtime.web_shell.supervisor.os.chmod") as chmod,
            patch("branespace.app.runtime.web_shell.supervisor.os.rmdir") as rmdir,
        ):
            restart_thread.start()
            self.assertTrue(readiness_started.wait(timeout=1.0))
            stop_thread.start()
            self.assertTrue(session._shutdown_requested.wait(timeout=1.0))
            self.assertTrue(stop_thread.is_alive())
            release_readiness.set()
            restart_thread.join(timeout=2.0)
            stop_thread.join(timeout=2.0)

        self.assertFalse(restart_thread.is_alive())
        self.assertFalse(stop_thread.is_alive())
        self.assertEqual(restart_results, [False])
        self.assertEqual(stop_errors, [])
        self.assertEqual(shutdown_calls, [[old_core], [new_core], [new_core]])
        spawn_core.assert_called_once()
        spawn_shell.assert_not_called()
        self.assertTrue(session._closed)
        self.assertEqual(session._children, [])
        session._control_listener.close.assert_called_once_with()
        session._control_thread.join.assert_called_once_with(timeout=1.0)
        session._core_listener.close.assert_called_once_with()
        session._shell_listener.close.assert_called_once_with()
        session._materialized.close.assert_called_once_with()
        session._runtime_lock.close.assert_called_once_with()
        close.assert_not_called()
        chmod.assert_called_once_with(session._runtime_parent, 0o700)
        rmdir.assert_called_once_with(session._runtime_parent)

    def test_slow_attempts_cannot_age_an_incident_out_of_its_retry_bound(self) -> None:
        session = _restart_session([])
        attempts: list[bool] = []
        monotonic = 0.0

        def fail_slowly(*, consume_restart_budget: bool = True) -> bool:
            nonlocal monotonic
            attempts.append(consume_restart_budget)
            if consume_restart_budget:
                session._restart_history.append(monotonic)
            monotonic += WEB_SHELL_CHILD_RESTART_WINDOW_SECONDS + 1.0
            return False

        with (
            patch(
                "branespace.app.runtime.web_shell.supervisor.time.monotonic",
                side_effect=lambda: monotonic,
            ),
            patch.object(WebShellSession, "_restart_children", side_effect=fail_slowly),
        ):
            restarted = session._restart_children_until_ready(exempt_first_attempt_from_budget=True)

        self.assertFalse(restarted)
        self.assertEqual(attempts, [False, *([True] * WEB_SHELL_CHILD_RESTART_LIMIT)])
        self.assertEqual(len(session._restart_history), 0)

    def test_old_child_cleanup_failure_is_terminal_before_any_spawn(self) -> None:
        old_core = Mock(role="Core")
        session = _restart_session([old_core])

        with (
            patch(
                "branespace.app.runtime.web_shell.supervisor._shutdown_children",
                side_effect=WebShellLaunchError("old cleanup incomplete"),
            ) as shutdown,
            patch("branespace.app.runtime.web_shell.supervisor._spawn_core") as spawn_core,
        ):
            restarted = session._restart_children_until_ready(exempt_first_attempt_from_budget=True)

        self.assertFalse(restarted)
        shutdown.assert_called_once_with([old_core])
        spawn_core.assert_not_called()
        self.assertEqual(session._children, [old_core])

    def test_new_child_cleanup_failure_is_terminal_before_another_spawn(self) -> None:
        old_core = Mock(role="Core")
        new_core = Mock(role="Core")
        session = _restart_session([old_core])

        with (
            patch(
                "branespace.app.runtime.web_shell.supervisor._shutdown_children",
                side_effect=(None, WebShellLaunchError("new cleanup incomplete")),
            ) as shutdown,
            patch(
                "branespace.app.runtime.web_shell.supervisor._spawn_core",
                return_value=(new_core, 1001),
            ) as spawn_core,
            patch(
                "branespace.app.runtime.web_shell.supervisor.receive_core_ready_v2_frame",
                side_effect=WebShellLaunchError("readiness failed"),
            ),
            patch("branespace.app.runtime.web_shell.supervisor._spawn_shell") as spawn_shell,
        ):
            restarted = session._restart_children_until_ready(exempt_first_attempt_from_budget=True)

        self.assertFalse(restarted)
        self.assertEqual(shutdown.call_count, 2)
        spawn_core.assert_called_once()
        spawn_shell.assert_not_called()
        self.assertEqual(session._children, [new_core])


class WebShellStorageSetupTransitionTests(unittest.TestCase):
    def setUp(self):
        # These transitions bind the real installed-runtime control endpoint.
        socket_parent = "/tmp" if os.name == "posix" else None
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=socket_parent))).resolve()
        self.spec = _spec(root)
        (self.spec.app_home / "config" / "supervisor-fixture").unlink()
        materialized_root = root / "materialized"
        materialized_root.mkdir()
        self.materialized = MaterializedWebShell(root=materialized_root)
        self.core_listener, self.shell_listener = _FakeListener(49153), _FakeListener(49152)
        self.core, self.shell = Mock(role="Core"), Mock(role="Shell")
        self.shell.process.poll.return_value = None
        self.trusted, self.setup = [], []
        self.order = []
        prefix = "branespace.app.runtime.web_shell.supervisor."
        for name, value in (
            ("verify_web_shell_release", Mock()),
            ("materialize_verified_web_shell", self.materialized),
        ):
            self.enterContext(patch(prefix + name, return_value=value))
        self.enterContext(
            patch(
                prefix + "_reserve_loopback_listener",
                side_effect=[
                    self.shell_listener,
                    self.core_listener,
                ],
            )
        )
        self.spawn_shell = self.enterContext(
            patch(prefix + "_spawn_shell", side_effect=self._shell)
        )
        self.spawn_core = self.enterContext(patch(prefix + "_spawn_core", side_effect=self._core))
        self.enterContext(patch(prefix + "receive_shell_ready_frame"))
        self.enterContext(
            patch(
                prefix + "receive_core_ready_v2_frame",
                return_value=WebShellCoreReadyV2(
                    core_origin="http://127.0.0.1:49153",
                    initial_trusted_launch=TrustedWebShellLaunch(
                        "http://127.0.0.1:49152/#branespace_handoff="
                        + "a" * 43
                        + "&branespace_presenter_handoff="
                        + "b" * 43
                    ),
                ),
            )
        )
        self.enterContext(patch(prefix + "_probe_shell"))

        def settle(children):
            # Model completed native cleanup, including observable process exit.
            for child in children:
                child.process.poll.return_value = 0

        self.shutdown = self.enterContext(patch(prefix + "_shutdown_children", side_effect=settle))

    def _shell(self, **kwargs):
        self.order.append("shell")
        self.assertEqual(kwargs["core_origin"], "http://127.0.0.1:49153")
        return self.shell, 101

    def _core(self, **kwargs):
        self.order.append("core")
        self.assertTrue(kwargs["listener_already_active"])
        self.assertIs(kwargs["listener"], self.core_listener)
        with (
            self.assertRaises(CoreStorageUnavailable),
            personal_storage_maintenance(self.spec.app_home),
        ):
            pass
        return self.core, 102

    def _setup(self, result, **kwargs):
        self.order.append("setup")
        self.assertIs(kwargs["listener"], self.core_listener)
        self.assertTrue(kwargs["is_alive"]())
        self.assertFalse(self.core_listener.closed or self.shell_listener.closed)
        with personal_storage_maintenance(self.spec.app_home):
            pass
        with self.assertRaises(WebShellRuntimeAlreadyActiveError):
            _acquire_installed_runtime_lock(self.spec.app_home)
        kwargs["launch_sink"]("http://127.0.0.1:49152/storage-setup#synthetic-private-setup")
        return result

    def _start(self, result):
        with patch(
            "branespace.app.server.application.storage_setup.run_storage_setup_server",
            side_effect=lambda **kwargs: self._setup(result, **kwargs),
        ):
            return start_web_shell(
                self.spec,
                trusted_launch_sink=self.trusted.append,
                setup_launch_sink=self.setup.append,
            )

    def test_recovered_plugin_update_opens_the_saved_shell_before_starting_core(self):
        from types import SimpleNamespace

        (self.spec.app_home / "config" / "supervisor-fixture").touch()
        retained = SimpleNamespace(intent=object())
        prefix = "branespace.app.runtime.web_shell.supervisor."
        with (
            patch(prefix + "pending_record_preparation", return_value=retained),
            patch(
                prefix + "complete_record_preparation",
                side_effect=lambda **_: self.order.append("recovery") or "completed",
            ) as recovery,
        ):
            session = self._start(True)
        self.assertEqual(self.order, ["shell", "recovery", "core"])
        self.assertEqual(self.setup, ["http://127.0.0.1:49152"])
        self.assertIs(recovery.call_args.kwargs["retained"], retained)
        self.assertIs(recovery.call_args.kwargs["listener"], self.core_listener)
        session.stop()

    def test_blank_setup_continues_with_same_listeners_and_new_core_pairing(self):
        session = self._start(True)
        self.assertIsNotNone(session)
        try:
            self.assertEqual(self.order, ["shell", "setup", "core"])
            self.assertEqual(len(self.setup), 1)
            self.assertEqual(len(self.trusted), 1)
            self.spawn_shell.assert_called_once()
            self.assertIs(session._core_listener, self.core_listener)
            self.assertIs(session._shell_listener, self.shell_listener)
        finally:
            session.stop()

    def test_desktop_shutdown_while_cold_monitor_waits_does_not_start_core(self):
        from types import SimpleNamespace

        from branespace.kernel.domain.domain_records.storage import RecordSchemaPreparationStopped

        def shutdown(**kwargs):
            result = request_installed_runtime_control(
                self.spec.app_home, WebShellControlRequest.create("shutdown")
            )
            self.assertEqual(result.state, "ok")
            self.assertFalse(kwargs["is_alive"]())
            raise RecordSchemaPreparationStopped

        (self.spec.app_home / "config" / "supervisor-fixture").touch()
        prefix = "branespace.app.runtime.web_shell.supervisor."
        with (
            patch(prefix + "pending_record_preparation", return_value=SimpleNamespace(intent=1)),
            patch(prefix + "complete_record_preparation", side_effect=shutdown),
        ):
            self.assertIsNone(self._start(True))
        self.spawn_core.assert_not_called()
        self.assertTrue(self.core_listener.closed and self.shell_listener.closed)

    def test_stopped_setup_does_not_start_core_or_disclose_pairing(self):
        self.assertIsNone(self._start(False))
        self.assertEqual(self.order, ["shell", "setup"])
        self.spawn_core.assert_not_called()
        self.assertEqual(self.trusted, [])
        self.assertTrue(self.core_listener.closed and self.shell_listener.closed)
        self.assertFalse(self.materialized.root.exists())
        with personal_storage_maintenance(self.spec.app_home):
            pass

    def test_shutdown_during_continue_prevents_core_and_releases_runtime(self):
        def cancelled_continue(**kwargs):
            self.assertTrue(kwargs["is_alive"]())
            result = request_installed_runtime_control(
                self.spec.app_home, WebShellControlRequest.create("shutdown")
            )
            self.assertEqual(result.state, "ok")
            self.assertFalse(kwargs["is_alive"]())
            # Continue may have already been acknowledged by the HTTP server.
            return True

        with patch(
            "branespace.app.server.application.storage_setup.run_storage_setup_server",
            side_effect=cancelled_continue,
        ):
            self.assertIsNone(
                start_web_shell(
                    self.spec,
                    trusted_launch_sink=self.trusted.append,
                    setup_launch_sink=self.setup.append,
                )
            )
        self.spawn_core.assert_not_called()
        self.assertEqual(self.trusted, [])
        _acquire_installed_runtime_lock(self.spec.app_home).close()

    def test_recovery_requires_explicit_setup_and_never_uses_trusted_sink(self):
        (self.spec.app_home / "config" / "interrupted-setup").write_text("retained")
        self.spec = replace(self.spec, storage_setup=True)
        self.assertIsNone(self._start(False))
        self.assertEqual(len(self.setup), 1)
        self.assertEqual(self.trusted, [])

    def test_setup_disclosure_failure_stops_without_core_or_private_error(self):
        def fail(_url):
            raise RuntimeError("synthetic-private-setup")

        with (
            patch(
                "branespace.app.server.application.storage_setup.run_storage_setup_server",
                side_effect=RuntimeError("synthetic-private-setup"),
            ),
            self.assertRaisesRegex(WebShellLaunchError, "storage setup failed") as raised,
        ):
            start_web_shell(self.spec, trusted_launch_sink=fail, setup_launch_sink=fail)
        self.assertNotIn("synthetic-private-setup", str(raised.exception))
        self.spawn_core.assert_not_called()
        self.assertTrue(self.core_listener.closed and self.shell_listener.closed)


def _restart_session(children: list[object]) -> WebShellSession:
    session = object.__new__(WebShellSession)
    session._native_handoff = None
    session._update_shutdown = None
    session._shutdown_requested = threading.Event()
    session._lock = threading.Lock()
    session._lifecycle_lock = threading.Lock()
    session._closed = False
    session._restart_history = deque()
    session._children = children
    session._core_listener = Mock()
    session._core_listener.getsockname.return_value = ("127.0.0.1", 49153)
    session._shell_listener = Mock()
    session._shell_listener.getsockname.return_value = ("127.0.0.1", 49152)
    session._spec = Mock()
    session._installation_id = "10000000-0000-4000-8000-000000000001"
    session._supervisor_lifetime_id = "10000000-0000-4000-8000-000000000009"
    session._shell_origin = "http://127.0.0.1:49152"
    session._release = Mock()
    session._materialized = Mock()
    session._runtime_parent = Mock()
    session._runtime_lock = Mock()
    session._control_listener = Mock()
    session._control_thread = Mock()
    session._storage_runtime_gate = MagicMock()
    return session


if __name__ == "__main__":
    unittest.main()
