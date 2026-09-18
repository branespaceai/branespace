from __future__ import annotations

import os
import threading
import unittest
from contextlib import suppress
from typing import Any
from unittest.mock import patch

import branespace.app.runtime.computer_supervisor as supervisor_module
import branespace.app.runtime.computer_supervisor_proxy as _proxy
from branespace.app.runtime.computer_supervisor import ComputerProviderSupervisorManager
from tests.support.computer.supervision.lifecycle import (
    _REAL_THREAD_EVENT,
    _THREAD_TIMEOUT_SECONDS,
    _capture_call,
    _require_clean_thread_outcome,
    _require_unavailable_outcome,
)
from tests.support.computer.supervision.supervisor import _SupervisorFixture


class _ObservedCloseCycleEvent:
    def __init__(self) -> None:
        self._event = _REAL_THREAD_EVENT()
        self.wait_entered = _REAL_THREAD_EVENT()

    def is_set(self) -> bool:
        return self._event.is_set()

    def set(self) -> None:
        self._event.set()

    def wait(self, timeout: float | None = None) -> bool:
        self.wait_entered.set()
        return self._event.wait(timeout)


class _CompletionGateLock:
    def __init__(
        self,
        exact_lock: Any,
        *,
        completion_thread: threading.Thread,
        entered: threading.Event,
        release: threading.Event,
    ) -> None:
        self._completion_thread = completion_thread
        self._entered = entered
        self._exact_lock = exact_lock
        self._gate_used = False
        self._release = release

    def __enter__(self):
        if threading.current_thread() is self._completion_thread and not self._gate_used:
            self._gate_used = True
            self._entered.set()
            if not self._release.wait(_THREAD_TIMEOUT_SECONDS):
                raise AssertionError("completion lock gate timed out")
        self._exact_lock.acquire()
        return self

    def __exit__(self, exception_type: object, exception: object, traceback: object) -> bool:
        del exception_type, exception, traceback
        self._exact_lock.release()
        return False


class ComputerSupervisorManagerLifecycleTests(unittest.TestCase):
    def test_repeated_endpoint_close_cannot_close_a_reused_descriptor(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        replacement_descriptor: int | None = None
        try:
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            liveness = object.__getattribute__(proxy, "_liveness_writer")
            exact_close = _proxy._close_socket_endpoint
            liveness_descriptor = liveness.fileno()
            interrupted = False

            def interrupt_liveness_once(endpoint: object) -> bool:
                nonlocal interrupted
                if endpoint is liveness and not interrupted:
                    interrupted = True
                    raise KeyboardInterrupt("injected liveness close interruption")
                return exact_close(endpoint)

            with patch.object(
                _proxy,
                "_close_socket_endpoint",
                side_effect=interrupt_liveness_once,
            ):
                proxy._request_close()

            self.assertTrue(interrupted)
            self.assertEqual(liveness.fileno(), liveness_descriptor)
            proxy._request_close()
            self.assertEqual(liveness.fileno(), -1)

            replacement_descriptor = os.open(os.devnull, os.O_RDONLY)
            if replacement_descriptor != liveness_descriptor:
                os.dup2(replacement_descriptor, liveness_descriptor)
                os.close(replacement_descriptor)
                replacement_descriptor = liveness_descriptor
            proxy._request_close()
            os.fstat(replacement_descriptor)

            proxy.close()
            custody = object.__getattribute__(proxy, "_custody")
            self.assertTrue(custody.snapshot().was_host_reaped)
        finally:
            if replacement_descriptor is not None:
                with suppress(OSError):
                    os.close(replacement_descriptor)
            manager.close()
            fixture.close()

    def test_initial_launch_close_reaps_attached_worker_and_fences_late_publication(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        exact_launch = supervisor_module._launch_worker
        worker_attached = threading.Event()
        release_launch = threading.Event()
        captured_proxies: list[Any] = []
        launch_outcomes: list[tuple[str, object]] = []
        close_outcomes: list[tuple[str, object]] = []
        launch_complete = threading.Event()
        close_complete = threading.Event()

        def launch_with_barrier(*args: object, **kwargs: object):
            proxy = exact_launch(*args, **kwargs)
            captured_proxies.append(proxy)
            worker_attached.set()
            if not release_launch.wait(_THREAD_TIMEOUT_SECONDS):
                raise AssertionError("test launch barrier timed out")
            return proxy

        launch_thread = threading.Thread(
            target=_capture_call,
            args=(
                lambda: manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                ),
                launch_outcomes,
                launch_complete,
            ),
            daemon=True,
        )
        close_thread = threading.Thread(
            target=_capture_call,
            args=(manager.close, close_outcomes, close_complete),
            daemon=True,
        )
        try:
            with patch.object(
                supervisor_module,
                "_launch_worker",
                side_effect=launch_with_barrier,
            ):
                launch_thread.start()
                self.assertTrue(
                    worker_attached.wait(_THREAD_TIMEOUT_SECONDS),
                    "worker did not attach to its in-flight launch control",
                )
                self.assertEqual(len(captured_proxies), 1)
                proxy = captured_proxies[0]
                custody = object.__getattribute__(proxy, "_custody")
                cleanup_complete = object.__getattribute__(proxy, "_cleanup_complete")

                close_thread.start()
                self.assertTrue(
                    cleanup_complete.wait(_THREAD_TIMEOUT_SECONDS),
                    "manager close did not reap the attached worker",
                )
                self.assertTrue(custody.snapshot().was_host_reaped)
                self.assertFalse(
                    launch_complete.is_set(),
                    "launch barrier did not retain the late publication attempt",
                )

                release_launch.set()
                self.assertTrue(launch_complete.wait(_THREAD_TIMEOUT_SECONDS))
                self.assertTrue(close_complete.wait(_THREAD_TIMEOUT_SECONDS))

            _require_unavailable_outcome(self, launch_outcomes)
            _require_clean_thread_outcome(self, close_outcomes)
            self.assertTrue(custody.snapshot().was_host_reaped)
            self.assertTrue(object.__getattribute__(manager, "_close_complete").is_set())
        finally:
            release_launch.set()
            launch_thread.join(_THREAD_TIMEOUT_SECONDS)
            close_thread.join(_THREAD_TIMEOUT_SECONDS)
            manager.close()
            fixture.close()

    def test_restart_close_reaps_replacement_and_fences_late_publication(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        original_proxy = None
        exact_launch = supervisor_module._launch_worker
        replacement_attached = threading.Event()
        release_restart = threading.Event()
        captured_replacements: list[Any] = []
        restart_outcomes: list[tuple[str, object]] = []
        close_outcomes: list[tuple[str, object]] = []
        restart_complete = threading.Event()
        close_complete = threading.Event()
        restart_thread: threading.Thread | None = None
        close_thread: threading.Thread | None = None

        def launch_replacement_with_barrier(*args: object, **kwargs: object):
            replacement = exact_launch(*args, **kwargs)
            captured_replacements.append(replacement)
            replacement_attached.set()
            if not release_restart.wait(_THREAD_TIMEOUT_SECONDS):
                raise AssertionError("test restart barrier timed out")
            return replacement

        try:
            original_proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            original_custody = object.__getattribute__(original_proxy, "_custody")
            restart_thread = threading.Thread(
                target=_capture_call,
                args=(
                    lambda: manager.restart_readiness(original_proxy),
                    restart_outcomes,
                    restart_complete,
                ),
                daemon=True,
            )
            close_thread = threading.Thread(
                target=_capture_call,
                args=(manager.close, close_outcomes, close_complete),
                daemon=True,
            )

            with patch.object(
                supervisor_module,
                "_launch_worker",
                side_effect=launch_replacement_with_barrier,
            ):
                restart_thread.start()
                self.assertTrue(
                    replacement_attached.wait(_THREAD_TIMEOUT_SECONDS),
                    "replacement did not attach to its in-flight launch control",
                )
                self.assertTrue(original_custody.snapshot().was_host_reaped)
                self.assertEqual(len(captured_replacements), 1)
                replacement = captured_replacements[0]
                replacement_custody = object.__getattribute__(
                    replacement,
                    "_custody",
                )
                replacement_cleanup = object.__getattribute__(
                    replacement,
                    "_cleanup_complete",
                )

                close_thread.start()
                self.assertTrue(
                    replacement_cleanup.wait(_THREAD_TIMEOUT_SECONDS),
                    "manager close did not reap the attached replacement",
                )
                self.assertTrue(replacement_custody.snapshot().was_host_reaped)
                self.assertFalse(
                    restart_complete.is_set(),
                    "restart barrier did not retain the late publication attempt",
                )

                release_restart.set()
                self.assertTrue(restart_complete.wait(_THREAD_TIMEOUT_SECONDS))
                self.assertTrue(close_complete.wait(_THREAD_TIMEOUT_SECONDS))

            _require_unavailable_outcome(self, restart_outcomes)
            _require_clean_thread_outcome(self, close_outcomes)
            self.assertTrue(original_custody.snapshot().was_host_reaped)
            self.assertTrue(replacement_custody.snapshot().was_host_reaped)
            self.assertTrue(object.__getattribute__(manager, "_close_complete").is_set())
        finally:
            release_restart.set()
            if restart_thread is not None:
                restart_thread.join(_THREAD_TIMEOUT_SECONDS)
            if close_thread is not None:
                close_thread.join(_THREAD_TIMEOUT_SECONDS)
            manager.close()
            if original_proxy is not None:
                custody = object.__getattribute__(original_proxy, "_custody")
                if custody.snapshot().is_observed_alive:
                    with suppress(BaseException):
                        supervisor_module._process._force_reap_exact_process(custody)
            fixture.close()

    def test_concurrent_close_callers_share_one_in_progress_cycle(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        proxy = None
        exact_group_reap = supervisor_module._bounded_reap_exact_proxy_group
        group_reap_entered = threading.Event()
        release_group_reap = threading.Event()
        close_cycle_created = threading.Event()
        observed_cycles: list[_ObservedCloseCycleEvent] = []
        first_outcomes: list[tuple[str, object]] = []
        second_outcomes: list[tuple[str, object]] = []
        first_complete = threading.Event()
        second_complete = threading.Event()

        def make_observed_close_cycle() -> _ObservedCloseCycleEvent:
            event = _ObservedCloseCycleEvent()
            observed_cycles.append(event)
            close_cycle_created.set()
            return event

        def reap_with_barrier(*args: object, **kwargs: object) -> None:
            group_reap_entered.set()
            if not release_group_reap.wait(_THREAD_TIMEOUT_SECONDS):
                raise AssertionError("test group-reap barrier timed out")
            exact_group_reap(*args, **kwargs)

        first_thread = threading.Thread(
            target=_capture_call,
            args=(manager.close, first_outcomes, first_complete),
            daemon=True,
        )
        second_thread = threading.Thread(
            target=_capture_call,
            args=(manager.close, second_outcomes, second_complete),
            daemon=True,
        )
        try:
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            with (
                patch.object(
                    supervisor_module.threading,
                    "Event",
                    new=make_observed_close_cycle,
                ),
                patch.object(
                    supervisor_module,
                    "_bounded_reap_exact_proxy_group",
                    side_effect=reap_with_barrier,
                ),
            ):
                first_thread.start()
                self.assertTrue(group_reap_entered.wait(_THREAD_TIMEOUT_SECONDS))
                self.assertTrue(close_cycle_created.is_set())
                self.assertEqual(len(observed_cycles), 1)

                second_thread.start()
                self.assertTrue(
                    observed_cycles[0].wait_entered.wait(_THREAD_TIMEOUT_SECONDS),
                    "second close did not join the shared close-cycle barrier",
                )
                self.assertFalse(first_complete.is_set())
                self.assertFalse(
                    second_complete.is_set(),
                    "second close returned before shared cleanup completed",
                )

                release_group_reap.set()
                self.assertTrue(first_complete.wait(_THREAD_TIMEOUT_SECONDS))
                self.assertTrue(second_complete.wait(_THREAD_TIMEOUT_SECONDS))

            _require_clean_thread_outcome(self, first_outcomes)
            _require_clean_thread_outcome(self, second_outcomes)
            custody = object.__getattribute__(proxy, "_custody")
            self.assertTrue(custody.snapshot().was_host_reaped)
        finally:
            release_group_reap.set()
            first_thread.join(_THREAD_TIMEOUT_SECONDS)
            second_thread.join(_THREAD_TIMEOUT_SECONDS)
            manager.close()
            fixture.close()

    def test_close_notification_is_delivered_once_across_repeated_close(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            original_on_closed = object.__getattribute__(proxy, "_on_closed")
            notifications: list[object] = []

            def count_and_notify(value: object) -> None:
                notifications.append(value)
                original_on_closed(value)

            object.__setattr__(proxy, "_on_closed", count_and_notify)
            proxy.close()
            proxy.close()
            manager.close()
            manager.close()

            self.assertEqual(notifications, [proxy])
            custody = object.__getattribute__(proxy, "_custody")
            self.assertTrue(custody.snapshot().was_host_reaped)
            self.assertEqual(
                object.__getattribute__(proxy, "_close_notification_state"),
                "complete",
            )
        finally:
            manager.close()
            fixture.close()

    def test_close_notification_retries_after_keyboard_interrupt_once(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            original_on_closed = object.__getattribute__(proxy, "_on_closed")
            attempts: list[object] = []

            def interrupt_once_then_notify(value: object) -> None:
                attempts.append(value)
                if len(attempts) == 1:
                    raise KeyboardInterrupt("injected close notification interrupt")
                original_on_closed(value)

            object.__setattr__(proxy, "_on_closed", interrupt_once_then_notify)
            proxy.close()
            self.assertEqual(attempts, [proxy])
            self.assertEqual(
                object.__getattribute__(proxy, "_close_notification_state"),
                "pending",
            )

            manager.close()
            manager.close()

            self.assertEqual(attempts, [proxy, proxy])
            custody = object.__getattribute__(proxy, "_custody")
            self.assertTrue(custody.snapshot().was_host_reaped)
            self.assertEqual(
                object.__getattribute__(proxy, "_close_notification_state"),
                "complete",
            )
        finally:
            manager.close()
            fixture.close()

    def test_finish_interruption_before_notification_leaves_retryable_pending_state(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            original_on_closed = object.__getattribute__(proxy, "_on_closed")
            notifications: list[object] = []

            def count_and_notify(value: object) -> None:
                notifications.append(value)
                original_on_closed(value)

            object.__setattr__(proxy, "_on_closed", count_and_notify)
            exact_finish = proxy._finish_close_with_fork_gate_held

            def finish_then_interrupt():
                result = exact_finish()
                self.assertEqual(result, (True, True))
                raise KeyboardInterrupt("injected finish-to-notification gap")

            with patch.object(
                type(proxy),
                "_finish_close_with_fork_gate_held",
                side_effect=finish_then_interrupt,
            ):
                proxy.close()

            self.assertEqual(notifications, [])
            self.assertEqual(
                object.__getattribute__(proxy, "_close_notification_state"),
                "pending",
            )
            self.assertIs(
                object.__getattribute__(manager, "_proxies").get(id(proxy)),
                proxy,
            )

            manager.close()

            self.assertEqual(notifications, [proxy])
            self.assertEqual(
                object.__getattribute__(proxy, "_close_notification_state"),
                "complete",
            )
            self.assertTrue(object.__getattribute__(manager, "_close_complete").is_set())
        finally:
            manager.close()
            fixture.close()

    def test_healthy_launch_survives_control_finalization_interruption(
        self,
    ) -> None:
        for phase in ("before_mark", "after_mark"):
            with self.subTest(phase=phase):
                fixture = _SupervisorFixture()
                manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
                try:

                    def interrupt_completion(
                        exact_manager: ComputerProviderSupervisorManager,
                        control: object,
                        expected_manager: ComputerProviderSupervisorManager = manager,
                        exact_phase: str = phase,
                    ) -> None:
                        self.assertIs(exact_manager, expected_manager)
                        if exact_phase == "after_mark":
                            control.mark_complete()
                        raise KeyboardInterrupt(f"injected {exact_phase} launch completion gap")

                    with patch.object(
                        type(manager),
                        "_complete_launch_control",
                        autospec=True,
                        side_effect=interrupt_completion,
                    ):
                        proxy = manager.launch(
                            recipe=fixture.recipe,
                            mounted_resource=fixture.mounted,
                            binding=fixture.binding,
                            declaration=fixture.declaration,
                        )

                    inflight = tuple(
                        object.__getattribute__(manager, "_inflight_launches").values()
                    )
                    self.assertEqual(len(inflight), 1)
                    control = inflight[0]
                    self.assertEqual(control.is_complete(), phase == "after_mark")
                    self.assertIs(control.snapshot_proxy(), proxy)
                    custody = object.__getattribute__(proxy, "_custody")
                    self.assertTrue(custody.snapshot().is_observed_alive)
                    self.assertTrue(
                        manager.recognizes_exact_ready_proxy(
                            proxy,
                            recipe=fixture.recipe,
                            mounted_resource=fixture.mounted,
                            binding=fixture.binding,
                            declaration=fixture.declaration,
                        )
                    )

                    manager.close()

                    self.assertEqual(
                        object.__getattribute__(manager, "_inflight_launches"),
                        {},
                    )
                    self.assertTrue(object.__getattribute__(manager, "_close_complete").is_set())
                finally:
                    manager.close()
                    fixture.close()

    def test_healthy_restart_survives_control_finalization_interruption(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            original = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )

            with patch.object(
                type(manager),
                "_complete_launch_control",
                autospec=True,
                side_effect=KeyboardInterrupt("injected restart completion gap"),
            ):
                replacement = manager.restart_readiness(original)

            inflight = tuple(object.__getattribute__(manager, "_inflight_launches").values())
            self.assertEqual(len(inflight), 1)
            self.assertIs(inflight[0].snapshot_proxy(), replacement)
            self.assertTrue(
                object.__getattribute__(original, "_custody").snapshot().was_host_reaped
            )
            self.assertTrue(
                object.__getattribute__(replacement, "_custody").snapshot().is_observed_alive
            )
            successor = manager.restart_readiness(replacement)
            self.assertTrue(
                object.__getattribute__(replacement, "_custody").snapshot().was_host_reaped
            )
            self.assertTrue(
                object.__getattribute__(successor, "_custody").snapshot().is_observed_alive
            )

            manager.close()

            self.assertEqual(
                object.__getattribute__(manager, "_inflight_launches"),
                {},
            )
            self.assertTrue(object.__getattribute__(manager, "_close_complete").is_set())
        finally:
            manager.close()
            fixture.close()

    def test_completion_cannot_reinsert_proxy_after_close_notification(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        completion_entered = threading.Event()
        release_completion = threading.Event()
        completion_outcomes: list[tuple[str, object]] = []
        completion_done = threading.Event()
        exact_lock = object.__getattribute__(manager, "_lock")
        completion_thread: threading.Thread | None = None
        try:
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            control = _proxy._ComputerSupervisorInFlightLaunchControl()
            self.assertTrue(
                control.attach_exact_custody(
                    object.__getattribute__(proxy, "_custody"),
                )
            )
            self.assertTrue(
                control.attach_parent_endpoints(
                    object.__getattribute__(proxy, "_control"),
                    object.__getattribute__(proxy, "_liveness_writer"),
                )
            )
            self.assertTrue(control.attach_exact_proxy(proxy))
            with exact_lock:
                object.__getattribute__(manager, "_inflight_launches")[id(control)] = control

            completion_thread = threading.Thread(
                target=_capture_call,
                args=(
                    lambda: manager._complete_launch_control(control),
                    completion_outcomes,
                    completion_done,
                ),
                daemon=True,
            )
            object.__setattr__(
                manager,
                "_lock",
                _CompletionGateLock(
                    exact_lock,
                    completion_thread=completion_thread,
                    entered=completion_entered,
                    release=release_completion,
                ),
            )
            completion_thread.start()
            self.assertTrue(completion_entered.wait(_THREAD_TIMEOUT_SECONDS))

            proxy.close()
            self.assertTrue(object.__getattribute__(proxy, "_cleanup_complete").is_set())
            self.assertEqual(
                object.__getattribute__(proxy, "_close_notification_state"),
                "complete",
            )
            self.assertNotIn(id(proxy), object.__getattribute__(manager, "_proxies"))

            release_completion.set()
            self.assertTrue(completion_done.wait(_THREAD_TIMEOUT_SECONDS))
            completion_thread.join(_THREAD_TIMEOUT_SECONDS)
            self.assertFalse(completion_thread.is_alive())
            _require_clean_thread_outcome(self, completion_outcomes)
            self.assertNotIn(id(proxy), object.__getattribute__(manager, "_proxies"))

            object.__setattr__(manager, "_lock", exact_lock)
            manager.close()
            manager.close()
            self.assertTrue(object.__getattribute__(manager, "_close_complete").is_set())
        finally:
            release_completion.set()
            if completion_thread is not None:
                completion_thread.join(_THREAD_TIMEOUT_SECONDS)
            object.__setattr__(manager, "_lock", exact_lock)
            manager.close()
            fixture.close()


if __name__ == "__main__":
    unittest.main()
