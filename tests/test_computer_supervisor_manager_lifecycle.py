from __future__ import annotations

import errno
import os
import threading
import time
import unittest
from collections.abc import Callable
from contextlib import suppress
from typing import Any
from unittest.mock import patch

from branespace.app.runtime import computer_supervisor as supervisor_module
from branespace.app.runtime.computer_supervisor import (
    ComputerProviderSupervisorManager,
    ComputerProviderSupervisorOutcomeUnknownError,
    ComputerProviderSupervisorUnavailableError,
)
from tests.test_computer_supervisor import _OPERATION_ID, _request, _SupervisorFixture

_THREAD_TIMEOUT_SECONDS = 5.0
_REAL_THREAD_EVENT = threading.Event


def _capture_call(
    call: Callable[[], object],
    outcomes: list[tuple[str, object]],
    complete: threading.Event,
) -> None:
    try:
        outcomes.append(("returned", call()))
    except BaseException as exception:
        outcomes.append(("raised", exception))
    finally:
        complete.set()


def _require_unavailable_outcome(
    test_case: unittest.TestCase,
    outcomes: list[tuple[str, object]],
) -> None:
    test_case.assertEqual(len(outcomes), 1)
    disposition, value = outcomes[0]
    test_case.assertEqual(disposition, "raised")
    test_case.assertIsInstance(value, ComputerProviderSupervisorUnavailableError)


def _require_clean_thread_outcome(
    test_case: unittest.TestCase,
    outcomes: list[tuple[str, object]],
) -> None:
    test_case.assertEqual(outcomes, [("returned", None)])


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


class _InsertThenInterruptProxyMap(dict[int, Any]):
    def __init__(self) -> None:
        super().__init__()
        self._armed = True

    def __setitem__(self, key: int, value: Any) -> None:
        super().__setitem__(key, value)
        if self._armed:
            self._armed = False
            raise KeyboardInterrupt("injected post-insert publication interruption")


class ComputerSupervisorManagerLifecycleTests(unittest.TestCase):
    def test_incomplete_close_revokes_frozen_lease_before_cleanup_returns(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            with patch.object(
                type(manager),
                "_run_close_cycle",
                autospec=True,
                return_value=False,
            ):
                manager.close()

            self.assertTrue(object.__getattribute__(manager, "_closed"))
            self.assertIs(
                object.__getattribute__(manager, "_leases").get(id(lease)),
                lease,
            )
            self.assertEqual(object.__getattribute__(lease, "_state"), "closed")
            self.assertEqual(object.__getattribute__(proxy, "_state"), "closed")
            self.assertTrue(object.__getattribute__(proxy, "_custody").snapshot().is_observed_alive)
            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
        finally:
            manager.close()
            fixture.close()

    def test_invocation_claim_and_manager_fence_linearize_before_dispatch(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        snapshot_entered = threading.Event()
        release_snapshot = threading.Event()
        invocation_complete = threading.Event()
        invocation_outcomes: list[tuple[str, object]] = []
        invocation_thread: threading.Thread | None = None
        exact_request_revalidator = (
            supervisor_module.revalidate_computer_execution_request_against_limits
        )
        exact_send_envelope = supervisor_module._send_envelope

        def revalidate_with_barrier(request: object, *, limits: object) -> object:
            snapshot_entered.set()
            if not release_snapshot.wait(_THREAD_TIMEOUT_SECONDS):
                raise AssertionError("request snapshot barrier timed out")
            return exact_request_revalidator(request, limits=limits)

        try:
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            invocation_thread = threading.Thread(
                target=_capture_call,
                args=(
                    lambda: lease.invoke(
                        request=_request(),
                        deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                        limits=fixture.declaration.limits,
                    ),
                    invocation_outcomes,
                    invocation_complete,
                ),
                daemon=True,
            )

            with (
                patch.object(
                    supervisor_module,
                    "revalidate_computer_execution_request_against_limits",
                    side_effect=revalidate_with_barrier,
                ),
                patch.object(
                    supervisor_module,
                    "_send_envelope",
                    wraps=exact_send_envelope,
                ) as send_envelope,
            ):
                invocation_thread.start()
                self.assertTrue(snapshot_entered.wait(_THREAD_TIMEOUT_SECONDS))
                self.assertEqual(object.__getattribute__(lease, "_state"), "consumed")

                manager.fence_invocation_admission()

                self.assertEqual(object.__getattribute__(proxy, "_state"), "closed")
                self.assertFalse(invocation_complete.is_set())
                release_snapshot.set()
                self.assertTrue(invocation_complete.wait(_THREAD_TIMEOUT_SECONDS))
                invocation_thread.join(_THREAD_TIMEOUT_SECONDS)
                self.assertFalse(invocation_thread.is_alive())
                send_envelope.assert_not_called()

            self.assertEqual(len(invocation_outcomes), 1)
            disposition, value = invocation_outcomes[0]
            self.assertEqual(disposition, "raised")
            self.assertIsInstance(
                value,
                ComputerProviderSupervisorOutcomeUnknownError,
            )
        finally:
            release_snapshot.set()
            if invocation_thread is not None:
                invocation_thread.join(_THREAD_TIMEOUT_SECONDS)
            manager.close()
            fixture.close()

    def test_concurrent_partial_close_cannot_reopen_invocation_admission(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        close_cycle_entered = threading.Event()
        release_close_cycle = threading.Event()
        first_complete = threading.Event()
        second_complete = threading.Event()
        first_outcomes: list[tuple[str, object]] = []
        second_outcomes: list[tuple[str, object]] = []
        first_thread: threading.Thread | None = None
        second_thread: threading.Thread | None = None

        def incomplete_close_cycle(
            exact_manager: ComputerProviderSupervisorManager,
            *,
            controls: object,
            proxies: object,
            aggregate_deadline: float,
        ) -> bool:
            del exact_manager, controls, proxies, aggregate_deadline
            close_cycle_entered.set()
            if not release_close_cycle.wait(_THREAD_TIMEOUT_SECONDS):
                raise AssertionError("incomplete close-cycle barrier timed out")
            return False

        try:
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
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

            with (
                patch.object(
                    type(manager),
                    "_run_close_cycle",
                    autospec=True,
                    side_effect=incomplete_close_cycle,
                ),
                patch.object(
                    supervisor_module,
                    "_manager_close_timeout_seconds",
                    return_value=0.05,
                ),
            ):
                first_thread.start()
                self.assertTrue(close_cycle_entered.wait(_THREAD_TIMEOUT_SECONDS))
                second_thread.start()
                self.assertTrue(second_complete.wait(_THREAD_TIMEOUT_SECONDS))
                self.assertFalse(first_complete.is_set())
                _require_clean_thread_outcome(self, second_outcomes)

                manager.fence_invocation_admission()
                with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                    lease.invoke(
                        request=_request(),
                        deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                        limits=fixture.declaration.limits,
                    )
                with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                    proxy.freeze_for_operation("00000000-0000-4000-8000-000000000099")
                with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                    manager.launch(
                        recipe=fixture.recipe,
                        mounted_resource=fixture.mounted,
                        binding=fixture.binding,
                        declaration=fixture.declaration,
                    )

                release_close_cycle.set()
                self.assertTrue(first_complete.wait(_THREAD_TIMEOUT_SECONDS))
                first_thread.join(_THREAD_TIMEOUT_SECONDS)
                second_thread.join(_THREAD_TIMEOUT_SECONDS)
                self.assertFalse(first_thread.is_alive())
                self.assertFalse(second_thread.is_alive())
                _require_clean_thread_outcome(self, first_outcomes)
        finally:
            release_close_cycle.set()
            if first_thread is not None:
                first_thread.join(_THREAD_TIMEOUT_SECONDS)
            if second_thread is not None:
                second_thread.join(_THREAD_TIMEOUT_SECONDS)
            manager.close()
            fixture.close()

    def test_proxy_map_insert_interruption_attempts_exact_cleanup_and_retains_fence(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        object.__setattr__(manager, "_proxies", _InsertThenInterruptProxyMap())
        try:
            with (
                patch.object(supervisor_module, "_WAITPID", return_value=(0, 0)),
                patch.object(
                    supervisor_module,
                    "_KILL_EXACT_PROCESS",
                    side_effect=OSError(errno.EPERM, "injected exact signal denial"),
                ),
                patch.object(supervisor_module, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.0),
                patch.object(supervisor_module, "_WORKER_TERMINATE_SECONDS", 0.0),
                patch.object(supervisor_module, "_WORKER_KILL_SECONDS", 0.0),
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
            self.assertTrue(control.cancellation_requested())
            self.assertFalse(control.is_published())
            self.assertTrue(object.__getattribute__(proxy, "_close_requested").is_set())
            self.assertEqual(
                object.__getattribute__(proxy, "_custody").snapshot().state,
                "OWNED_RUNNING",
            )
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
        finally:
            manager.close()
            fixture.close()

    def test_publication_mark_interruption_returns_ready_proxy_and_reconciles_lazily(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            with patch.object(
                supervisor_module._ComputerSupervisorInFlightLaunchControl,
                "mark_published",
                side_effect=KeyboardInterrupt("injected publication mark interruption"),
            ):
                proxy = manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            inflight = tuple(object.__getattribute__(manager, "_inflight_launches").values())
            self.assertEqual(len(inflight), 1)
            control = inflight[0]
            self.assertTrue(control.cancellation_requested())
            self.assertFalse(control.is_published())
            self.assertTrue(
                manager.recognizes_exact_ready_proxy(
                    proxy,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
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
                    type(value) is supervisor_module._ComputerSupervisorInFlightLaunchControl
                    for value in supervisor_module._FORK_SENSITIVE_PROXIES.values()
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
                patch.object(supervisor_module, "_WAITPID", return_value=(0, 0)),
                patch.object(
                    supervisor_module,
                    "_KILL_EXACT_PROCESS",
                    side_effect=OSError(errno.EPERM, "injected exact signal denial"),
                ),
                patch.object(supervisor_module, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.0),
                patch.object(supervisor_module, "_WORKER_TERMINATE_SECONDS", 0.0),
                patch.object(supervisor_module, "_WORKER_KILL_SECONDS", 0.0),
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
                supervisor_module._FORK_SENSITIVE_PROXIES.get(id(control)),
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
                patch.object(supervisor_module, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.01),
                patch.object(supervisor_module, "_WORKER_TERMINATE_SECONDS", 0.01),
                patch.object(supervisor_module, "_WORKER_KILL_SECONDS", 0.01),
            ):
                manager.close()

            self.assertTrue(custody.snapshot().was_host_reaped)
            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertNotIn(id(control), supervisor_module._FORK_SENSITIVE_PROXIES)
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
                patch.object(supervisor_module, "_WAITPID", return_value=(0, 0)),
                patch.object(
                    supervisor_module,
                    "_KILL_EXACT_PROCESS",
                    side_effect=OSError(errno.EPERM, "injected exact signal denial"),
                ),
                patch.object(supervisor_module, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.0),
                patch.object(supervisor_module, "_WORKER_TERMINATE_SECONDS", 0.0),
                patch.object(supervisor_module, "_WORKER_KILL_SECONDS", 0.0),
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
                    supervisor_module._ExactChildCustody,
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
                patch.object(supervisor_module, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.01),
                patch.object(supervisor_module, "_WORKER_TERMINATE_SECONDS", 0.01),
                patch.object(supervisor_module, "_WORKER_KILL_SECONDS", 0.01),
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
            self.assertNotIn(id(proxy), supervisor_module._FORK_SENSITIVE_PROXIES)
            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertEqual(object.__getattribute__(manager, "_proxies"), {})
        finally:
            manager.close()
            fixture.close()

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
            exact_close = supervisor_module._close_socket_endpoint
            liveness_descriptor = liveness.fileno()
            interrupted = False

            def interrupt_liveness_once(endpoint: object) -> bool:
                nonlocal interrupted
                if endpoint is liveness and not interrupted:
                    interrupted = True
                    raise KeyboardInterrupt("injected liveness close interruption")
                return exact_close(endpoint)

            with patch.object(
                supervisor_module,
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
                        supervisor_module._force_reap_exact_process(custody)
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
            control = supervisor_module._ComputerSupervisorInFlightLaunchControl()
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
