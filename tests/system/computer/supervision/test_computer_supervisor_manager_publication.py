from __future__ import annotations

import errno
import threading
import time
import unittest
from typing import Any
from unittest.mock import patch

import branespace.app.runtime.computer_supervisor as supervisor_module
import branespace.app.runtime.computer_supervisor_protocol as _protocol
import branespace.app.runtime.computer_supervisor_proxy as _proxy
from branespace.app.runtime.computer_supervisor import ComputerProviderSupervisorManager
from tests.support.computer.supervision.lifecycle import (
    _THREAD_TIMEOUT_SECONDS,
    ComputerProviderSupervisorOutcomeUnknownError,
    ComputerProviderSupervisorUnavailableError,
    _capture_call,
    _require_clean_thread_outcome,
)
from tests.support.computer.supervision.supervisor import (
    _OPERATION_ID,
    _request,
    _SupervisorFixture,
)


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
        exact_request_revalidator = _protocol.revalidate_computer_execution_request_against_limits
        exact_send_envelope = _proxy._send_envelope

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
                    _protocol,
                    "revalidate_computer_execution_request_against_limits",
                    side_effect=revalidate_with_barrier,
                ),
                patch.object(
                    _proxy,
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
                _proxy._ComputerSupervisorInFlightLaunchControl,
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


if __name__ == "__main__":
    unittest.main()
