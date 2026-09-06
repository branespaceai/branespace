from __future__ import annotations

import threading
import unittest
from collections import deque
from unittest.mock import Mock, patch

from branespace.app.runtime.web_shell_protocol import WebShellCoreReadyV2
from branespace.app.runtime.web_shell_supervisor import (
    WEB_SHELL_CHILD_RESTART_LIMIT,
    WEB_SHELL_CHILD_RESTART_WINDOW_SECONDS,
    WebShellLaunchError,
    WebShellSession,
)


class WebShellSupervisorRestartSafetyTests(unittest.TestCase):
    def test_keyboard_interrupt_during_restart_cleans_custody_and_propagates(self) -> None:
        old_core = Mock(role="Core")
        new_core = Mock(role="Core")
        session = _restart_session([old_core])

        with (
            patch("branespace.app.runtime.web_shell_supervisor._shutdown_children") as shutdown,
            patch(
                "branespace.app.runtime.web_shell_supervisor._spawn_core",
                return_value=(new_core, 1001),
            ) as spawn_core,
            patch(
                "branespace.app.runtime.web_shell_supervisor.receive_core_ready_v2_frame",
                side_effect=KeyboardInterrupt,
            ),
            patch("branespace.app.runtime.web_shell_supervisor._spawn_shell") as spawn_shell,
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
                "branespace.app.runtime.web_shell_supervisor._shutdown_children",
                side_effect=shutdown,
            ),
            patch("branespace.app.runtime.web_shell_supervisor._spawn_core") as spawn_core,
            patch("branespace.app.runtime.web_shell_supervisor._close_quietly") as close,
            patch("branespace.app.runtime.web_shell_supervisor.os.chmod") as chmod,
            patch("branespace.app.runtime.web_shell_supervisor.os.rmdir") as rmdir,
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
        close.assert_called_once_with(session._runtime_lock_descriptor)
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
                "branespace.app.runtime.web_shell_supervisor._shutdown_children",
                side_effect=shutdown,
            ),
            patch(
                "branespace.app.runtime.web_shell_supervisor._spawn_core",
                return_value=(new_core, 1001),
            ) as spawn_core,
            patch(
                "branespace.app.runtime.web_shell_supervisor.receive_core_ready_v2_frame",
                side_effect=receive_ready,
            ),
            patch("branespace.app.runtime.web_shell_supervisor._spawn_shell") as spawn_shell,
            patch("branespace.app.runtime.web_shell_supervisor._close_quietly") as close,
            patch("branespace.app.runtime.web_shell_supervisor.os.chmod") as chmod,
            patch("branespace.app.runtime.web_shell_supervisor.os.rmdir") as rmdir,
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
        close.assert_called_once_with(session._runtime_lock_descriptor)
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
                "branespace.app.runtime.web_shell_supervisor.time.monotonic",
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
                "branespace.app.runtime.web_shell_supervisor._shutdown_children",
                side_effect=WebShellLaunchError("old cleanup incomplete"),
            ) as shutdown,
            patch("branespace.app.runtime.web_shell_supervisor._spawn_core") as spawn_core,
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
                "branespace.app.runtime.web_shell_supervisor._shutdown_children",
                side_effect=(None, WebShellLaunchError("new cleanup incomplete")),
            ) as shutdown,
            patch(
                "branespace.app.runtime.web_shell_supervisor._spawn_core",
                return_value=(new_core, 1001),
            ) as spawn_core,
            patch(
                "branespace.app.runtime.web_shell_supervisor.receive_core_ready_v2_frame",
                side_effect=WebShellLaunchError("readiness failed"),
            ),
            patch("branespace.app.runtime.web_shell_supervisor._spawn_shell") as spawn_shell,
        ):
            restarted = session._restart_children_until_ready(exempt_first_attempt_from_budget=True)

        self.assertFalse(restarted)
        self.assertEqual(shutdown.call_count, 2)
        spawn_core.assert_called_once()
        spawn_shell.assert_not_called()
        self.assertEqual(session._children, [new_core])


def _restart_session(children: list[object]) -> WebShellSession:
    session = object.__new__(WebShellSession)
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
    session._runtime_lock_descriptor = 101
    session._control_listener = Mock()
    session._control_thread = Mock()
    return session


if __name__ == "__main__":
    unittest.main()
