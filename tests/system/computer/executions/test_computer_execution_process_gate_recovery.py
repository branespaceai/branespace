from __future__ import annotations

import gc
import threading
import unittest
from contextvars import Context
from unittest.mock import patch
from weakref import ref

from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGateError,
    ComputerExecutionProcessGateErrorCode,
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownState,
    HttpIdempotencyGateLease,
    PhysicalResourceGateAcquireState,
    PhysicalResourceGateOperationHandoff,
)
from tests.support.computer.supervision.gates import (
    _PHYSICAL_LOCK_A,
    _PHYSICAL_LOCK_B,
    _THREAD_TIMEOUT_SECONDS,
    _acquire_physical,
    _operation_id,
    _record_thread_call,
    _scope,
)


class ComputerExecutionProcessGateTests(unittest.TestCase):
    def test_dead_physical_handoffs_are_swept_without_destructor_transfer(self) -> None:
        class InjectedAbort(BaseException):
            pass

        unclaimed_gates = ComputerExecutionProcessGates()
        unclaimed = PhysicalResourceGateOperationHandoff()
        unclaimed_result = unclaimed_gates.try_acquire_physical_resource(
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
            handoff=unclaimed,
        )
        self.assertIs(
            unclaimed_result.state,
            PhysicalResourceGateAcquireState.ACQUIRED,
        )
        unclaimed_ref = ref(unclaimed)

        def abort_finalize(_handoff: object) -> None:
            raise InjectedAbort

        with patch.object(
            unclaimed_gates,
            "_finalize_physical_handoff",
            new=abort_finalize,
        ):
            del unclaimed
            gc.collect()
        self.assertIsNone(unclaimed_ref())

        replacement, replacement_handoff = _acquire_physical(
            unclaimed_gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
        )
        self.assertIs(replacement.state, PhysicalResourceGateAcquireState.ACQUIRED)
        self.assertIsNone(
            unclaimed_gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A)
        )
        replacement_handoff.close_proven_pre_t1()

        claimed_gates = ComputerExecutionProcessGates()
        operation_id = _operation_id()
        claimed_result, claimed = _acquire_physical(
            claimed_gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=operation_id,
        )
        self.assertIs(claimed_result.state, PhysicalResourceGateAcquireState.ACQUIRED)
        claimed_ref = ref(claimed)

        def abort_release(**kwargs: object) -> None:
            del kwargs
            raise InjectedAbort

        with (
            patch.object(
                claimed_gates,
                "_finalize_physical_handoff",
                new=abort_finalize,
            ),
            patch.object(
                claimed_gates,
                "_release_physical_slot_locked",
                new=abort_release,
            ),
        ):
            del claimed
            gc.collect()
            first_shutdown = claimed_gates.finish_shutdown(timeout_seconds=0.0)
        self.assertIsNone(claimed_ref())
        self.assertIs(
            first_shutdown.state,
            ComputerExecutionProcessGateShutdownState.INCOMPLETE,
        )
        self.assertEqual(first_shutdown.active_physical_leases, 1)

        completed = claimed_gates.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            completed.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(
            claimed_gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A),
            operation_id,
        )

    def test_dead_http_lease_is_swept_after_destructor_and_release_faults(self) -> None:
        class InjectedAbort(BaseException):
            pass

        gates = ComputerExecutionProcessGates()
        lease = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="dead-http-custody",
        )
        lease_ref = ref(lease)

        def abort_retain(_lease: object) -> None:
            raise InjectedAbort

        def abort_release(**kwargs: object) -> None:
            del kwargs
            raise InjectedAbort

        with (
            patch.object(
                gates,
                "_retain_orphaned_http_lease",
                new=abort_retain,
            ),
            patch.object(
                gates,
                "_release_http_slot_locked",
                new=abort_release,
            ),
        ):
            del lease
            gc.collect()
            first_shutdown = gates.finish_shutdown(timeout_seconds=0.0)
        self.assertIsNone(lease_ref())
        self.assertIs(
            first_shutdown.state,
            ComputerExecutionProcessGateShutdownState.INCOMPLETE,
        )
        self.assertEqual(first_shutdown.active_http_leases, 1)
        completed = gates.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            completed.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(completed.active_http_leases, 0)

    def test_http_waiter_retries_retained_orphan_immediately_after_wake(self) -> None:
        class InjectedAbort(BaseException):
            pass

        gates = ComputerExecutionProcessGates()
        lease = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="orphan-wake",
        )
        started = threading.Event()
        acquired = threading.Event()
        outcomes: list[object] = []

        def wait_for_orphan_release() -> None:
            started.set()
            try:
                replacement = gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key="orphan-wake",
                )
                outcomes.append(replacement)
                acquired.set()
                replacement.close()
            except BaseException as error:
                outcomes.append(error)
                acquired.set()

        waiter = threading.Thread(target=wait_for_orphan_release, context=Context())
        waiter.start()
        self.assertTrue(started.wait(_THREAD_TIMEOUT_SECONDS))
        self.assertFalse(acquired.wait(0.05))
        original_release = object.__getattribute__(gates, "_release_http_slot_locked")
        release_attempts = 0

        def fail_once_then_release(**kwargs: object) -> None:
            nonlocal release_attempts
            release_attempts += 1
            if release_attempts == 1:
                raise InjectedAbort
            original_release(**kwargs)  # type: ignore[arg-type]

        with patch.object(
            gates,
            "_release_http_slot_locked",
            new=fail_once_then_release,
        ):
            del lease
            gc.collect()
            self.assertTrue(acquired.wait(_THREAD_TIMEOUT_SECONDS))
        waiter.join(_THREAD_TIMEOUT_SECONDS)

        self.assertFalse(waiter.is_alive())
        self.assertEqual(len(outcomes), 1)
        self.assertNotIsInstance(outcomes[0], BaseException)
        self.assertGreaterEqual(release_attempts, 2)

    def test_http_waiter_progresses_when_explicit_close_raises_after_delete(self) -> None:
        class InjectedAbort(BaseException):
            pass

        gates = ComputerExecutionProcessGates()
        lease = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="close-after-delete",
        )
        started = threading.Event()
        acquired = threading.Event()
        outcomes: list[object] = []

        def wait_for_release() -> None:
            started.set()
            try:
                replacement = gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key="close-after-delete",
                )
                outcomes.append(replacement)
                replacement.close()
            except BaseException as error:
                outcomes.append(error)
            finally:
                acquired.set()

        waiter = threading.Thread(target=wait_for_release, context=Context())
        waiter.start()
        self.assertTrue(started.wait(_THREAD_TIMEOUT_SECONDS))
        self.assertFalse(acquired.wait(0.05))
        original_release = object.__getattribute__(gates, "_release_http_slot_locked")
        release_calls = 0

        def raise_once_after_delete(**kwargs: object) -> None:
            nonlocal release_calls
            release_calls += 1
            original_release(**kwargs)  # type: ignore[arg-type]
            if release_calls == 1:
                raise InjectedAbort

        with (
            patch.object(
                gates,
                "_release_http_slot_locked",
                new=raise_once_after_delete,
            ),
            self.assertRaises(InjectedAbort),
        ):
            lease.close()

        self.assertTrue(acquired.wait(_THREAD_TIMEOUT_SECONDS))
        waiter.join(_THREAD_TIMEOUT_SECONDS)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(len(outcomes), 1)
        self.assertNotIsInstance(outcomes[0], BaseException)

    def test_http_heartbeat_sweeps_dead_lease_without_any_cleanup_notification(
        self,
    ) -> None:
        class InjectedAbort(BaseException):
            pass

        gates = ComputerExecutionProcessGates()

        def ignore_dead_callback(_handle_ref: object) -> None:
            return

        def abort_retain(_lease: object) -> None:
            raise InjectedAbort

        with patch.object(
            gates,
            "_dead_slot_handle_collected",
            new=ignore_dead_callback,
        ):
            lease = gates.acquire_http_idempotency(
                scope=_scope(),
                idempotency_key="heartbeat-orphan",
            )
        started = threading.Event()
        acquired = threading.Event()
        outcomes: list[object] = []

        def wait_for_orphan() -> None:
            started.set()
            try:
                replacement = gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key="heartbeat-orphan",
                )
                outcomes.append(replacement)
                replacement.close()
            except BaseException as error:
                outcomes.append(error)
            finally:
                acquired.set()

        waiter = threading.Thread(target=wait_for_orphan, context=Context())
        waiter.start()
        self.assertTrue(started.wait(_THREAD_TIMEOUT_SECONDS))
        self.assertFalse(acquired.wait(0.01))
        with patch.object(
            gates,
            "_retain_orphaned_http_lease",
            new=abort_retain,
        ):
            del lease
            gc.collect()

        self.assertTrue(acquired.wait(_THREAD_TIMEOUT_SECONDS))
        waiter.join(_THREAD_TIMEOUT_SECONDS)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(len(outcomes), 1)
        self.assertNotIsInstance(outcomes[0], BaseException)

    def test_unrelated_initial_sweep_notifies_waiter_after_destructor_entry_failure(
        self,
    ) -> None:
        class InjectedAbort(BaseException):
            pass

        gates = ComputerExecutionProcessGates()

        def ignore_dead_callback(_handle_ref: object) -> None:
            return

        def abort_retain(_lease: object) -> None:
            raise InjectedAbort

        with patch.object(
            gates,
            "_dead_slot_handle_collected",
            new=ignore_dead_callback,
        ):
            lease = gates.acquire_http_idempotency(
                scope=_scope(),
                idempotency_key="unrelated-sweep-orphan",
            )
        started = threading.Event()
        acquired = threading.Event()
        outcomes: list[object] = []

        def wait_for_orphan() -> None:
            started.set()
            try:
                replacement = gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key="unrelated-sweep-orphan",
                )
                outcomes.append(replacement)
                replacement.close()
            except BaseException as error:
                outcomes.append(error)
            finally:
                acquired.set()

        with patch(
            "branespace.app.services.computer_executions.process_gates._HTTP_GATE_RECHECK_SECONDS",
            10.0,
        ):
            waiter = threading.Thread(target=wait_for_orphan, context=Context())
            waiter.start()
            self.assertTrue(started.wait(_THREAD_TIMEOUT_SECONDS))
            self.assertFalse(acquired.wait(0.05))
            with patch.object(
                gates,
                "_retain_orphaned_http_lease",
                new=abort_retain,
            ):
                del lease
                gc.collect()
            self.assertFalse(acquired.wait(0.05))

            physical, physical_handoff = _acquire_physical(
                gates,
                physical_resource_lock_id=_PHYSICAL_LOCK_A,
                operation_id=_operation_id(),
            )
            self.assertIs(physical.state, PhysicalResourceGateAcquireState.ACQUIRED)
            self.assertTrue(acquired.wait(_THREAD_TIMEOUT_SECONDS))
            physical_handoff.close_proven_pre_t1()

        waiter.join(_THREAD_TIMEOUT_SECONDS)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(len(outcomes), 1)
        self.assertNotIsInstance(outcomes[0], BaseException)

    def test_lost_unclaimed_acquisition_result_clean_releases_without_quarantine(self) -> None:
        gates = ComputerExecutionProcessGates()
        operation_id = _operation_id()
        handoff = PhysicalResourceGateOperationHandoff()
        result = gates.try_acquire_physical_resource(
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=operation_id,
            handoff=handoff,
        )
        self.assertIs(result.state, PhysicalResourceGateAcquireState.ACQUIRED)
        self.assertFalse(hasattr(result, "lease"))
        del result
        del handoff
        gc.collect()

        self.assertIsNone(
            gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A)
        )
        retried, retried_handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
        )
        self.assertIs(retried.state, PhysicalResourceGateAcquireState.ACQUIRED)
        retried_handoff.close_proven_pre_t1()

    def test_handoff_claim_reuse_and_cross_manager_use_fail_closed(self) -> None:
        first_manager = ComputerExecutionProcessGates()
        second_manager = ComputerExecutionProcessGates()
        handoff = PhysicalResourceGateOperationHandoff()
        result = first_manager.try_acquire_physical_resource(
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
            handoff=handoff,
        )
        self.assertIs(result.state, PhysicalResourceGateAcquireState.ACQUIRED)
        handoff.claim()
        with self.assertRaises(ComputerExecutionProcessGateError) as duplicate_claim:
            handoff.claim()
        self.assertEqual(
            duplicate_claim.exception.code,
            ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE,
        )
        with self.assertRaises(ComputerExecutionProcessGateError) as cross_manager:
            second_manager.try_acquire_physical_resource(
                physical_resource_lock_id=_PHYSICAL_LOCK_B,
                operation_id=_operation_id(),
                handoff=handoff,
            )
        self.assertEqual(
            cross_manager.exception.code,
            ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE,
        )
        self.assertTrue(handoff.active)
        handoff.close_proven_pre_t1()
        with self.assertRaises(ComputerExecutionProcessGateError) as reuse:
            first_manager.try_acquire_physical_resource(
                physical_resource_lock_id=_PHYSICAL_LOCK_B,
                operation_id=_operation_id(),
                handoff=handoff,
            )
        self.assertEqual(
            reuse.exception.code,
            ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE,
        )

    def test_copied_private_fields_cannot_forge_exact_slot_handle_identity(self) -> None:
        gates = ComputerExecutionProcessGates()
        http = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="exact-handle-identity",
        )
        forged_http = HttpIdempotencyGateLease(
            _manager=object.__getattribute__(http, "_manager"),
            _key=object.__getattribute__(http, "_key"),
            _lease_id=object.__getattribute__(http, "_lease_id"),
            _owner=object.__getattribute__(http, "_owner"),
        )
        with self.assertRaises(ComputerExecutionProcessGateError) as forged_http_close:
            forged_http.close()
        self.assertEqual(
            forged_http_close.exception.code,
            ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE,
        )
        self.assertTrue(http.active)

        result, handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
            http_idempotency_lease=http,
        )
        self.assertIs(result.state, PhysicalResourceGateAcquireState.ACQUIRED)
        forged_handoff = PhysicalResourceGateOperationHandoff()
        for field_name in (
            "_lease_id",
            "_manager",
            "_manager_token",
            "_operation_id",
            "_owner",
            "_physical_resource_lock_id",
            "_state",
        ):
            object.__setattr__(
                forged_handoff,
                field_name,
                object.__getattribute__(handoff, field_name),
            )
        with self.assertRaises(ComputerExecutionProcessGateError) as forged_close:
            forged_handoff.close_proven_pre_t1()
        self.assertEqual(
            forged_close.exception.code,
            ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE,
        )
        self.assertTrue(handoff.active)

        finalizer = gates.begin_shutdown()
        with self.assertRaises(ComputerExecutionProcessGateError) as shutdown_http:
            finalizer.close_http_idempotency(forged_http)
        self.assertEqual(
            shutdown_http.exception.code,
            ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE,
        )
        with self.assertRaises(ComputerExecutionProcessGateError) as shutdown_physical:
            finalizer.close_physical_proven_pre_t1(forged_handoff)
        self.assertEqual(
            shutdown_physical.exception.code,
            ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE,
        )
        finalizer.close_physical_proven_pre_t1(handoff)
        finalizer.close_http_idempotency(http)

    def test_unclaimed_handoff_cannot_be_claimed_by_another_thread(self) -> None:
        gates = ComputerExecutionProcessGates()
        handoff = PhysicalResourceGateOperationHandoff()
        result = gates.try_acquire_physical_resource(
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
            handoff=handoff,
        )
        self.assertIs(result.state, PhysicalResourceGateAcquireState.ACQUIRED)
        outcomes: list[object] = []
        done = threading.Event()
        thread = threading.Thread(
            target=_record_thread_call,
            context=Context(),
            kwargs={"call": handoff.claim, "result": outcomes, "done": done},
        )
        thread.start()
        self.assertTrue(done.wait(_THREAD_TIMEOUT_SECONDS))
        thread.join(_THREAD_TIMEOUT_SECONDS)

        self.assertEqual(len(outcomes), 1)
        self.assertIsInstance(outcomes[0], ComputerExecutionProcessGateError)
        self.assertEqual(
            outcomes[0].code,
            ComputerExecutionProcessGateErrorCode.FOREIGN_OWNER,
        )
        handoff.claim()
        handoff.close_proven_pre_t1()


if __name__ == "__main__":
    unittest.main()
