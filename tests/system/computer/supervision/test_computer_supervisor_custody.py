from __future__ import annotations

import errno
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from contextlib import suppress
from unittest.mock import patch

import branespace.app.runtime.computer_supervisor_proxy as _proxy
from branespace.app.runtime import computer_supervisor as supervisor_module
from branespace.app.runtime.computer_supervisor import (
    ComputerProviderSupervisorManager,
    ComputerProviderSupervisorOutcomeUnknownError,
    ComputerProviderSupervisorUnavailableError,
)
from tests.support.computer.supervision.supervisor import (
    _OPERATION_ID,
    _request,
    _SupervisorFixture,
)


def _spawn_exact_child(*, exit_code: int, delay_seconds: float) -> tuple[object, int]:
    process = subprocess.Popen(
        (
            sys.executable,
            "-I",
            "-B",
            "-c",
            (f"import os,time;time.sleep({delay_seconds!r});os._exit({exit_code!r})"),
        ),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    custody = supervisor_module._process._ExactChildCustody(process)
    if process._child_created:
        raise AssertionError("exact child launch handle remained child-owned")
    return custody, custody.exact_pid


class ComputerSupervisorExactChildCustodyTests(unittest.TestCase):
    def test_only_exact_waitpid_status_can_prove_a_clean_exit(self) -> None:
        exact_popen = subprocess.Popen
        launched_argument_prefixes: list[tuple[str, ...]] = []

        def launch_and_capture(*args, **kwargs):
            process = exact_popen(*args, **kwargs)
            launched_argument_prefixes.append(process.args[:4])
            return process

        with patch.object(subprocess, "Popen", side_effect=launch_and_capture):
            custody, _ = _spawn_exact_child(exit_code=0, delay_seconds=0.01)

        observation = supervisor_module._process._wait_for_exact_terminal(
            custody,
            timeout_seconds=2,
        )

        self.assertEqual(observation.state, "EXACT_EXITED")
        self.assertTrue(observation.was_host_reaped)
        self.assertTrue(observation.is_clean_exit)
        self.assertEqual(
            launched_argument_prefixes,
            [(sys.executable, "-I", "-B", "-c")],
        )

    def test_exact_nonzero_exit_is_reaped_but_never_clean(self) -> None:
        custody, _ = _spawn_exact_child(exit_code=9, delay_seconds=0.01)

        observation = supervisor_module._process._wait_for_exact_terminal(
            custody,
            timeout_seconds=2,
        )

        self.assertEqual(observation.state, "EXACT_EXITED")
        self.assertTrue(observation.was_host_reaped)
        self.assertFalse(observation.is_clean_exit)
        self.assertTrue(os.WIFEXITED(observation.raw_wait_status))
        self.assertEqual(os.WEXITSTATUS(observation.raw_wait_status), 9)

    def test_competing_reaper_of_exit_nine_is_permanent_custody_loss(self) -> None:
        custody, exact_pid = _spawn_exact_child(exit_code=9, delay_seconds=0.01)
        observed_pid, raw_status = os.waitpid(exact_pid, 0)
        self.assertEqual(observed_pid, exact_pid)
        self.assertTrue(os.WIFEXITED(raw_status))
        self.assertEqual(os.WEXITSTATUS(raw_status), 9)

        first = custody.observe_nohang()
        second = custody.observe_nohang()

        self.assertEqual(first.state, "LOST")
        self.assertEqual(second.state, "LOST")
        self.assertFalse(first.was_host_reaped)
        self.assertFalse(first.is_clean_exit)

    def test_waitpid_keyboard_interrupt_retains_resumable_running_custody(self) -> None:
        custody, _ = _spawn_exact_child(exit_code=0, delay_seconds=10)
        try:
            with (
                patch.object(
                    supervisor_module._process,
                    "_WAITPID",
                    side_effect=KeyboardInterrupt("injected exact wait interrupt"),
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                custody.observe_nohang()

            self.assertEqual(custody.snapshot().state, "OWNED_RUNNING")
        finally:
            supervisor_module._process._force_reap_exact_process(custody)
        self.assertEqual(custody.snapshot().state, "EXACT_EXITED")

    def test_non_eintr_wait_error_remains_owned_and_retryable_without_signal(self) -> None:
        custody, _ = _spawn_exact_child(exit_code=0, delay_seconds=10)
        try:
            with (
                patch.object(
                    supervisor_module._process,
                    "_WAITPID",
                    side_effect=OSError(errno.EIO, "injected wait failure"),
                ),
                patch.object(supervisor_module._process, "_KILL_EXACT_PROCESS") as exact_kill,
                self.assertRaises(OSError),
            ):
                supervisor_module._process._force_reap_exact_process(custody)
            exact_kill.assert_not_called()
            self.assertEqual(custody.snapshot().state, "OWNED_RUNNING")
        finally:
            supervisor_module._process._force_reap_exact_process(custody)
        self.assertEqual(custody.snapshot().state, "EXACT_EXITED")

    def test_signal_keyboard_interrupt_retains_resumable_running_custody(self) -> None:
        custody, _ = _spawn_exact_child(exit_code=0, delay_seconds=10)
        try:
            with (
                patch.object(
                    supervisor_module._process,
                    "_KILL_EXACT_PROCESS",
                    side_effect=KeyboardInterrupt("injected exact signal interrupt"),
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                supervisor_module._process._force_reap_exact_process(custody)

            self.assertEqual(custody.snapshot().state, "OWNED_RUNNING")
        finally:
            supervisor_module._process._force_reap_exact_process(custody)
        self.assertEqual(custody.snapshot().state, "EXACT_EXITED")

    def test_process_lookup_with_exact_wait_still_running_remains_retryable(self) -> None:
        custody, _ = _spawn_exact_child(exit_code=0, delay_seconds=10)
        try:
            with (
                patch.object(supervisor_module._process, "_WAITPID", return_value=(0, 0)),
                patch.object(
                    supervisor_module._process,
                    "_KILL_EXACT_PROCESS",
                    side_effect=ProcessLookupError("injected signal lookup failure"),
                ),
                self.assertRaises(ProcessLookupError),
            ):
                custody.signal_exact(signal.SIGTERM)
            self.assertEqual(custody.snapshot().state, "OWNED_RUNNING")
        finally:
            supervisor_module._process._force_reap_exact_process(custody)
        self.assertEqual(custody.snapshot().state, "EXACT_EXITED")

    def test_signal_oserror_keeps_live_proxy_tracked_for_repeat_close(self) -> None:
        fixture = _SupervisorFixture(teardown_mode="hang")
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        invocation_outcomes: list[BaseException] = []
        invocation_thread: threading.Thread | None = None
        try:
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            custody = object.__getattribute__(proxy, "_custody")
            cleanup_complete = object.__getattribute__(proxy, "_cleanup_complete")
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            def invoke() -> None:
                try:
                    lease.invoke(
                        request=_request(),
                        deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                        limits=fixture.declaration.limits,
                    )
                except BaseException as exception:
                    invocation_outcomes.append(exception)

            invocation_thread = threading.Thread(target=invoke)
            invocation_thread.start()
            deadline = time.monotonic() + 2
            while object.__getattribute__(proxy, "_state") != "verifying_response":
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.002)

            with (
                patch.object(_proxy, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.01),
                patch.object(
                    supervisor_module._process,
                    "_WORKER_GRACEFUL_EXIT_SECONDS",
                    0.01,
                ),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.01),
                patch.object(
                    supervisor_module._process,
                    "_KILL_EXACT_PROCESS",
                    side_effect=OSError(errno.EPERM, "injected signal denial"),
                ),
            ):
                manager.close()

            invocation_thread.join(2)
            self.assertFalse(invocation_thread.is_alive())
            self.assertEqual(len(invocation_outcomes), 1)
            self.assertIsInstance(
                invocation_outcomes[0],
                ComputerProviderSupervisorOutcomeUnknownError,
            )
            self.assertEqual(custody.snapshot().state, "OWNED_RUNNING")
            self.assertFalse(cleanup_complete.is_set())
            self.assertIs(
                object.__getattribute__(manager, "_proxies").get(id(proxy)),
                proxy,
            )

            with (
                patch.object(supervisor_module._process, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.01),
            ):
                manager.close()
            self.assertTrue(cleanup_complete.is_set())
            self.assertTrue(custody.snapshot().was_host_reaped)
        finally:
            if invocation_thread is not None:
                invocation_thread.join(2)
            manager.close()
            fixture.close()

    def test_competing_reaper_denies_ready_restart(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            custody = object.__getattribute__(proxy, "_custody")
            exact_pid = custody.exact_pid
            os.kill(exact_pid, signal.SIGKILL)
            observed_pid, _ = os.waitpid(exact_pid, 0)
            self.assertEqual(observed_pid, exact_pid)

            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                manager.restart_readiness(proxy)

            self.assertEqual(custody.snapshot().state, "LOST")
            self.assertFalse(custody.snapshot().was_host_reaped)
        finally:
            manager.close()
            fixture.close()

    def test_interrupted_manager_reap_does_not_drop_live_ownership(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        proxy = None
        try:
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            cleanup_complete = object.__getattribute__(proxy, "_cleanup_complete")

            with (
                patch.object(
                    supervisor_module,
                    "_bounded_reap_exact_proxy_group",
                    side_effect=KeyboardInterrupt("injected group reap interrupt"),
                ),
                patch.object(
                    supervisor_module,
                    "_force_reap_exact_proxy_group",
                    side_effect=KeyboardInterrupt("injected force reap interrupt"),
                ),
                patch.object(supervisor_module._process, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.01),
            ):
                manager.close()

            self.assertFalse(cleanup_complete.is_set())
            self.assertIs(
                object.__getattribute__(manager, "_proxies").get(id(proxy)),
                proxy,
            )

            manager.close()
            self.assertTrue(cleanup_complete.is_set())
            self.assertNotIn(
                id(proxy),
                object.__getattribute__(manager, "_proxies"),
            )
        finally:
            manager.close()
            if proxy is not None:
                custody = object.__getattribute__(proxy, "_custody")
                if custody.snapshot().state == "OWNED_RUNNING":
                    with suppress(BaseException):
                        supervisor_module._process._force_reap_exact_process(custody)
            fixture.close()


if __name__ == "__main__":
    unittest.main()
