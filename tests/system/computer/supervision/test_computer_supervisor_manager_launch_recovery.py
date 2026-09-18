from __future__ import annotations

import errno
import os
import signal
import socket
import threading
import time
import unittest
from contextlib import suppress
from typing import Any
from unittest.mock import patch

import branespace.app.runtime.computer_supervisor as supervisor_module
import branespace.app.runtime.computer_supervisor_proxy as _proxy
from branespace.app.runtime.computer_supervisor import ComputerProviderSupervisorManager
from tests.support.computer.supervision.lifecycle import (
    ComputerProviderSupervisorUnavailableError,
)
from tests.support.computer.supervision.supervisor import _SupervisorFixture


class ComputerSupervisorManagerLifecycleTests(unittest.TestCase):
    def test_stalled_popen_returns_bounded_without_launch_and_late_child_is_reaped(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        entered = threading.Event()
        release = threading.Event()
        late_reaped = threading.Event()
        send_launch_calls: list[object] = []
        failures: list[BaseException] = []

        def stalled_popen(*args: object, **kwargs: object) -> _LateFakeProcess:
            del args, kwargs
            entered.set()
            release.wait(timeout=2)
            return _LateFakeProcess()

        def launch() -> None:
            try:
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            except BaseException as error:
                failures.append(error)

        launch_thread = threading.Thread(target=launch, daemon=True)
        try:
            with (
                patch.object(supervisor_module, "COMPUTER_SUPERVISOR_SPAWN_CEILING_SECONDS", 0.05),
                patch.object(supervisor_module.subprocess, "Popen", side_effect=stalled_popen),
                patch.object(
                    supervisor_module,
                    "_send_launch",
                    side_effect=lambda *args, **kwargs: send_launch_calls.append((args, kwargs)),
                ),
                patch.object(
                    supervisor_module._process,
                    "_force_reap_exact_process",
                    side_effect=lambda custody: late_reaped.set() or custody.snapshot(),
                ),
            ):
                started = time.monotonic()
                launch_thread.start()
                self.assertTrue(entered.wait(1.0))
                launch_thread.join(timeout=0.5)
                elapsed = time.monotonic() - started
                self.assertFalse(launch_thread.is_alive())
                self.assertLess(elapsed, 0.5)
                self.assertEqual(len(failures), 1)
                self.assertIsInstance(failures[0], ComputerProviderSupervisorUnavailableError)
                self.assertEqual(send_launch_calls, [])
                self.assertEqual(object.__getattribute__(manager, "_proxies"), {})

                manager.close()
                self.assertTrue(object.__getattribute__(manager, "_close_complete").is_set())
                release.set()
                self.assertTrue(late_reaped.wait(1.0))
        finally:
            release.set()
            launch_thread.join(timeout=2)
            manager.close()
            fixture.close()

    def test_late_popen_owns_duplicate_fds_and_cannot_close_reused_caller_fd(self) -> None:
        control_parent, control_child = socket.socketpair()
        liveness_parent, liveness_child = socket.socketpair()
        original_control_fd = control_child.fileno()
        original_liveness_fd = liveness_child.fileno()
        entered = threading.Event()
        release = threading.Event()
        late_reaped = threading.Event()
        captured_arguments: list[tuple[str, ...]] = []
        captured_pass_fds: list[tuple[int, ...]] = []
        fake_process = _LateFakeProcess()
        launch_control = _proxy._ComputerSupervisorInFlightLaunchControl()
        custody = supervisor_module._ExactChildCustody()
        self.assertTrue(launch_control.attach_exact_custody(custody))
        reused_fd: int | None = None

        def stalled_popen(
            arguments: tuple[str, ...],
            **kwargs: object,
        ) -> _LateFakeProcess:
            captured_arguments.append(tuple(arguments))
            captured_pass_fds.append(tuple(kwargs["pass_fds"]))  # type: ignore[arg-type]
            entered.set()
            release.wait(timeout=2)
            return fake_process

        def reap_late(exact_custody: object) -> object:
            self.assertEqual(exact_custody.exact_pid, fake_process.pid)  # type: ignore[attr-defined]
            late_reaped.set()
            return exact_custody.snapshot()  # type: ignore[attr-defined]

        try:
            with (
                patch.object(supervisor_module, "COMPUTER_SUPERVISOR_SPAWN_CEILING_SECONDS", 0.05),
                patch.object(supervisor_module.subprocess, "Popen", side_effect=stalled_popen),
                patch.object(
                    supervisor_module._process,
                    "_force_reap_exact_process",
                    side_effect=reap_late,
                ),
                self.assertRaisesRegex(RuntimeError, "exact child acquisition failed"),
            ):
                supervisor_module._spawn_and_adopt_exact_process(
                    launch_control=launch_control,
                    custody=custody,
                    executable_arguments=("python", "-I", "-m", "worker"),
                    control_descriptor=original_control_fd,
                    liveness_descriptor=original_liveness_fd,
                    expected_parent_pid=os.getpid(),
                )

            self.assertTrue(entered.is_set())
            self.assertEqual(len(captured_pass_fds), 1)
            owned = captured_pass_fds[0]
            self.assertEqual(len(owned), 2)
            self.assertNotIn(original_control_fd, owned)
            self.assertNotIn(original_liveness_fd, owned)
            self.assertEqual(captured_arguments[0][-3:-1], tuple(map(str, owned)))
            self.assertIsNone(object.__getattribute__(launch_control, "_spawn_process"))
            self.assertEqual(custody.snapshot().state, "PENDING_SPAWN")

            control_parent.close()
            liveness_parent.close()
            control_child.close()
            replacement = os.open(os.devnull, os.O_RDONLY)
            if replacement == original_control_fd:
                reused_fd = replacement
            else:
                os.dup2(replacement, original_control_fd)
                os.close(replacement)
                reused_fd = original_control_fd
            with patch.object(
                supervisor_module._process,
                "_force_reap_exact_process",
                side_effect=reap_late,
            ):
                release.set()
                self.assertTrue(late_reaped.wait(1.0))
            os.fstat(reused_fd)
            for descriptor in owned:
                with self.assertRaises(OSError):
                    os.fstat(descriptor)
        finally:
            release.set()
            for endpoint in (control_parent, control_child, liveness_parent, liveness_child):
                with suppress(OSError):
                    endpoint.close()
            if reused_fd is not None:
                with suppress(OSError):
                    os.close(reused_fd)

    def test_post_start_interruption_aborts_helper_before_popen(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        exact_start = threading.Thread.start
        exact_popen = supervisor_module.subprocess.Popen

        def start_then_interrupt(thread: threading.Thread) -> None:
            exact_start(thread)
            raise KeyboardInterrupt("injected post-start interruption")

        try:
            with (
                patch.object(
                    supervisor_module.threading.Thread,
                    "start",
                    autospec=True,
                    side_effect=start_then_interrupt,
                ),
                patch.object(
                    supervisor_module.subprocess,
                    "Popen",
                    wraps=exact_popen,
                ) as popen,
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            popen.assert_not_called()
            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertEqual(object.__getattribute__(manager, "_proxies"), {})
        finally:
            manager.close()
            fixture.close()

    def test_late_process_custody_failure_uses_exact_pid_kill_and_wait_fallback(
        self,
    ) -> None:
        process = _LateFakeProcess()
        wait_events: list[BaseException | tuple[int, int]] = [
            OSError(errno.EINTR, "injected wait interruption"),
            (0, 0),
            (process.pid, 0),
        ]
        wait_calls: list[tuple[int, int]] = []
        kill_calls: list[tuple[int, int]] = []

        def waitpid(pid: int, options: int) -> tuple[int, int]:
            wait_calls.append((pid, options))
            event = wait_events.pop(0)
            if isinstance(event, BaseException):
                raise event
            return event

        with (
            patch.object(
                supervisor_module._process,
                "_ExactChildCustody",
                side_effect=MemoryError("injected late custody failure"),
            ),
            patch.object(supervisor_module._process, "_WAITPID", side_effect=waitpid),
            patch.object(
                supervisor_module._process,
                "_KILL_EXACT_PROCESS",
                side_effect=lambda pid, number: kill_calls.append((pid, number)),
            ),
        ):
            supervisor_module._process._reap_late_process(process)

        self.assertEqual(
            wait_calls,
            [
                (process.pid, os.WNOHANG),
                (process.pid, os.WNOHANG),
                (process.pid, 0),
            ],
        )
        self.assertEqual(kill_calls, [(process.pid, signal.SIGKILL)])
        self.assertEqual(wait_events, [])

    def test_pre_spawn_custody_construction_failure_releases_empty_ticket(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            with (
                patch.object(
                    supervisor_module,
                    "_ExactChildCustody",
                    side_effect=MemoryError("injected pre-spawn custody failure"),
                ),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertEqual(object.__getattribute__(manager, "_proxies"), {})
            self.assertFalse(
                any(
                    type(value) is _proxy._ComputerSupervisorInFlightLaunchControl
                    for value in supervisor_module._process._FORK_SENSITIVE_PROXIES.values()
                )
            )
        finally:
            manager.close()
            fixture.close()

    def test_preproxy_failure_retains_raw_custody_for_manager_takeover(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            with (
                patch.object(
                    supervisor_module,
                    "_new_launching_supervisor_proxy",
                    side_effect=MemoryError("injected proxy construction failure"),
                ),
                patch.object(supervisor_module._process, "_WAITPID", return_value=(0, 0)),
                patch.object(
                    supervisor_module._process,
                    "_KILL_EXACT_PROCESS",
                    side_effect=OSError(errno.EPERM, "injected exact signal denial"),
                ),
                patch.object(supervisor_module._process, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.0),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.0),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.0),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            inflight = tuple(object.__getattribute__(manager, "_inflight_launches").values())
            self.assertEqual(len(inflight), 1)
            control = inflight[0]
            self.assertIsNone(control.snapshot_proxy())
            custody = control.snapshot_custody()
            self.assertIsNotNone(custody)
            self.assertEqual(custody.snapshot().state, "OWNED_RUNNING")
            self.assertFalse(control.is_complete())
            self.assertIs(
                supervisor_module._process._FORK_SENSITIVE_PROXIES.get(id(control)),
                control,
            )
            control.mark_complete()
            self.assertTrue(control.is_complete())
            with (
                patch.object(supervisor_module, "_spawn_and_adopt_exact_process") as spawn,
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            spawn.assert_not_called()

            with (
                patch.object(supervisor_module._process, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.01),
            ):
                manager.close()

            self.assertTrue(custody.snapshot().was_host_reaped)
            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertNotIn(id(control), supervisor_module._process._FORK_SENSITIVE_PROXIES)
            self.assertTrue(object.__getattribute__(manager, "_close_complete").is_set())
        finally:
            manager.close()
            fixture.close()

    def test_unpublished_attached_proxy_fences_same_seal_until_exact_cleanup(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            with (
                patch.object(
                    supervisor_module,
                    "_send_launch",
                    side_effect=KeyboardInterrupt("injected post-attachment failure"),
                ),
                patch.object(supervisor_module._process, "_WAITPID", return_value=(0, 0)),
                patch.object(
                    supervisor_module._process,
                    "_KILL_EXACT_PROCESS",
                    side_effect=OSError(errno.EPERM, "injected exact signal denial"),
                ),
                patch.object(supervisor_module._process, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.0),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.0),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.0),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            inflight = tuple(object.__getattribute__(manager, "_inflight_launches").values())
            self.assertEqual(len(inflight), 1)
            control = inflight[0]
            proxy = control.snapshot_proxy()
            self.assertIsNotNone(proxy)
            custody = object.__getattribute__(proxy, "_custody")
            self.assertFalse(control.is_published())
            self.assertEqual(custody.snapshot().state, "OWNED_RUNNING")
            with (
                patch.object(supervisor_module, "_spawn_and_adopt_exact_process") as spawn,
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            spawn.assert_not_called()

            proxy.close()
            self.assertTrue(custody.snapshot().was_host_reaped)
            replacement = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            self.assertIsNot(replacement, proxy)
        finally:
            manager.close()
            fixture.close()

    def test_failed_restart_fences_same_seal_until_predecessor_exact_cleanup(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            original = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            custody = object.__getattribute__(original, "_custody")
            with (
                patch.object(
                    type(original),
                    "_close_process",
                    autospec=True,
                    return_value=False,
                ),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.restart_readiness(original)

            inflight = tuple(object.__getattribute__(manager, "_inflight_launches").values())
            self.assertEqual(len(inflight), 1)
            control = inflight[0]
            self.assertIs(control.snapshot_predecessor_proxy(), original)
            self.assertIsNone(control.snapshot_proxy())
            self.assertIsNone(control.snapshot_custody())
            self.assertTrue(custody.snapshot().is_observed_alive)
            with (
                patch.object(supervisor_module, "_spawn_and_adopt_exact_process") as spawn,
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            spawn.assert_not_called()

            original.close()
            self.assertTrue(custody.snapshot().was_host_reaped)
            replacement = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            self.assertIsNot(replacement, original)
        finally:
            manager.close()
            fixture.close()

    def test_preclaim_restart_failure_does_not_fence_ready_predecessor(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            original = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            with (
                patch.object(
                    type(original),
                    "_claim_readiness_restart",
                    autospec=True,
                    side_effect=KeyboardInterrupt("injected pre-claim failure"),
                ),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.restart_readiness(original)

            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertTrue(
                manager.recognizes_exact_ready_proxy(
                    original,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            replacement = manager.restart_readiness(original)
            self.assertIsNot(replacement, original)
        finally:
            manager.close()
            fixture.close()

    def test_adoption_failure_retains_detached_spawn_handle_until_takeover(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            with (
                patch.object(
                    supervisor_module._process._ExactChildCustody,
                    "_resume_pending_adoption_locked",
                    side_effect=OSError(errno.EIO, "injected custody adoption failure"),
                ),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            inflight = tuple(object.__getattribute__(manager, "_inflight_launches").values())
            self.assertEqual(len(inflight), 1)
            control = inflight[0]
            retained_process = object.__getattribute__(control, "_spawn_process")
            custody = control.snapshot_custody()
            self.assertIsNotNone(retained_process)
            self.assertFalse(retained_process._child_created)
            self.assertIsNotNone(custody)
            self.assertEqual(object.__getattribute__(custody, "_state"), "PENDING_SPAWN")
            self.assertFalse(control.is_complete())

            with (
                patch.object(supervisor_module._process, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.01),
            ):
                manager.close()

            self.assertTrue(custody.snapshot().was_host_reaped)
            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertTrue(object.__getattribute__(manager, "_close_complete").is_set())
        finally:
            manager.close()
            fixture.close()

    def test_factory_return_interruption_recovers_attached_registered_proxy(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        exact_factory = supervisor_module._new_launching_supervisor_proxy
        captured: list[Any] = []

        def construct_then_interrupt(*args: object, **kwargs: object):
            exact_factory(*args, **kwargs)
            launch_control = kwargs["launch_control"]
            proxy = launch_control.snapshot_proxy()
            captured.append(proxy)
            raise KeyboardInterrupt("injected factory return interruption")

        try:
            with (
                patch.object(
                    supervisor_module,
                    "_new_launching_supervisor_proxy",
                    side_effect=construct_then_interrupt,
                ),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            self.assertEqual(len(captured), 1)
            proxy = captured[0]
            custody = object.__getattribute__(proxy, "_custody")
            self.assertTrue(custody.snapshot().was_host_reaped)
            self.assertTrue(object.__getattribute__(proxy, "_cleanup_complete").is_set())
            self.assertNotIn(id(proxy), supervisor_module._process._FORK_SENSITIVE_PROXIES)
            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertEqual(object.__getattribute__(manager, "_proxies"), {})
        finally:
            manager.close()
            fixture.close()


class _LateFakeProcess:
    pid = 765_432

    def __init__(self) -> None:
        self._child_created = True


if __name__ == "__main__":
    unittest.main()
