from __future__ import annotations

import threading
import unittest
from contextvars import Context
from unittest.mock import patch

from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGateError,
    ComputerExecutionProcessGateErrorCode,
    ComputerExecutionProcessGates,
    PhysicalResourceGateAcquireState,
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
    def test_update_busy_probe_observes_leases_without_shutdown_or_quarantine(self):
        gates = ComputerExecutionProcessGates()
        self.assertFalse(gates.has_active_work())
        http = gates.acquire_http_idempotency(scope=_scope(), idempotency_key="update-probe")
        self.addCleanup(lambda: http.close() if http.active else None)
        self.assertTrue(gates.has_active_work())
        physical, handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
            http_idempotency_lease=http,
        )
        self.assertIs(physical.state, PhysicalResourceGateAcquireState.ACQUIRED)
        try:
            for _ in range(3):
                self.assertTrue(gates.has_active_work())
                self.assertFalse(
                    gates.is_physical_resource_quarantined(
                        physical_resource_lock_id=_PHYSICAL_LOCK_A
                    )
                )
        finally:
            handoff.close_proven_pre_t1()
        self.assertTrue(gates.has_active_work())
        http.close()
        self.assertFalse(gates.has_active_work())
        # The observation has not withdrawn admission for the next operation.
        with gates.acquire_http_idempotency(scope=_scope(), idempotency_key="after-update-probe"):
            self.assertTrue(gates.has_active_work())
        self.assertFalse(gates.has_active_work())

    def test_update_busy_probe_rejects_foreign_process_before_touching_lock(self):
        gates = ComputerExecutionProcessGates()
        with (
            patch(
                "branespace.app.services.computer_executions.custody.gates.os.getpid",
                return_value=gates._process_id + 1,
            ),
            self.assertRaises(ComputerExecutionProcessGateError),
        ):
            gates.has_active_work()

    def test_same_http_key_waits_and_serializes_admission(self) -> None:
        gates = ComputerExecutionProcessGates()
        first = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="same-key",
        )
        started = threading.Event()
        acquired = threading.Event()
        release = threading.Event()
        outcomes: list[object] = []

        def acquire_duplicate() -> None:
            started.set()
            try:
                lease = gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key="same-key",
                    timeout_seconds=2.0,
                )
                outcomes.append(lease)
                acquired.set()
                release.wait(_THREAD_TIMEOUT_SECONDS)
                lease.close()
            except BaseException as exc:
                outcomes.append(exc)

        thread = threading.Thread(target=acquire_duplicate, context=Context())
        thread.start()
        self.assertTrue(started.wait(_THREAD_TIMEOUT_SECONDS))
        self.assertFalse(acquired.wait(0.05))
        first.close()
        self.assertTrue(acquired.wait(_THREAD_TIMEOUT_SECONDS))
        release.set()
        thread.join(_THREAD_TIMEOUT_SECONDS)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(outcomes), 1)
        self.assertNotIsInstance(outcomes[0], BaseException)

    def test_distinct_http_keys_and_scopes_do_not_block_each_other(self) -> None:
        gates = ComputerExecutionProcessGates()
        first = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="key-a",
        )
        acquired = threading.Event()
        release = threading.Event()
        outcomes: list[object] = []

        def acquire_distinct() -> None:
            try:
                key_lease = gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key="key-b",
                )
                scope_lease = gates.acquire_http_idempotency(
                    scope=_scope(authority_scope="scope-b"),
                    idempotency_key="key-a",
                )
                outcomes.extend((key_lease, scope_lease))
                acquired.set()
                release.wait(_THREAD_TIMEOUT_SECONDS)
                scope_lease.close()
                key_lease.close()
            except BaseException as exc:
                outcomes.append(exc)

        thread = threading.Thread(target=acquire_distinct)
        thread.start()
        self.assertTrue(acquired.wait(_THREAD_TIMEOUT_SECONDS))
        release.set()
        thread.join(_THREAD_TIMEOUT_SECONDS)
        first.close()

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(outcomes), 2)
        self.assertTrue(all(not isinstance(value, BaseException) for value in outcomes))

    def test_http_wait_timeout_is_a_fixed_non_echoing_error(self) -> None:
        gates = ComputerExecutionProcessGates()
        secret_marker = "wait-key-marker"
        first = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key=secret_marker,
        )
        outcomes: list[object] = []
        done = threading.Event()
        thread = threading.Thread(
            target=_record_thread_call,
            context=Context(),
            kwargs={
                "call": lambda: gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key=secret_marker,
                    timeout_seconds=0.01,
                ),
                "result": outcomes,
                "done": done,
            },
        )
        thread.start()
        self.assertTrue(done.wait(_THREAD_TIMEOUT_SECONDS))
        thread.join(_THREAD_TIMEOUT_SECONDS)
        first.close()

        self.assertEqual(len(outcomes), 1)
        error = outcomes[0]
        self.assertIsInstance(error, ComputerExecutionProcessGateError)
        self.assertEqual(
            error.code,
            ComputerExecutionProcessGateErrorCode.WAIT_TIMEOUT,
        )
        self.assertNotIn(secret_marker, str(error))
        self.assertNotIn(secret_marker, repr(error))

    def test_tampered_scope_is_revalidated_before_key_admission(self) -> None:
        gates = ComputerExecutionProcessGates()
        tampered_scope = _scope()
        object.__setattr__(
            tampered_scope,
            "authority_scope",
            ["scope-leak-marker", "mutable-leak-marker"],
        )

        with self.assertRaises(ComputerExecutionProcessGateError) as captured:
            gates.acquire_http_idempotency(
                scope=tampered_scope,
                idempotency_key="tampered-scope",
            )
        self.assertEqual(
            captured.exception.code,
            ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT,
        )
        self.assertNotIn("scope-leak-marker", str(captured.exception))
        self.assertNotIn("mutable-leak-marker", repr(captured.exception))

    def test_scope_snapshot_survives_original_mutation_during_duplicate_wait(self) -> None:
        gates = ComputerExecutionProcessGates()
        original_scope = _scope()
        first = gates.acquire_http_idempotency(
            scope=original_scope,
            idempotency_key="snapshot-key",
        )
        object.__setattr__(
            original_scope,
            "authority_scope",
            ["later", "mutation"],
        )
        started = threading.Event()
        acquired = threading.Event()
        release = threading.Event()
        outcomes: list[object] = []

        def acquire_duplicate() -> None:
            started.set()
            try:
                lease = gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key="snapshot-key",
                    timeout_seconds=2.0,
                )
                outcomes.append(lease)
                acquired.set()
                release.wait(_THREAD_TIMEOUT_SECONDS)
                lease.close()
            except BaseException as exc:
                outcomes.append(exc)

        thread = threading.Thread(target=acquire_duplicate, context=Context())
        thread.start()
        self.assertTrue(started.wait(_THREAD_TIMEOUT_SECONDS))
        self.assertFalse(acquired.wait(0.05))
        first.close()
        self.assertTrue(acquired.wait(_THREAD_TIMEOUT_SECONDS))
        release.set()
        thread.join(_THREAD_TIMEOUT_SECONDS)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(outcomes), 1)
        self.assertNotIsInstance(outcomes[0], BaseException)

    def test_physical_aliases_exclude_each_other_without_blocking(self) -> None:
        gates = ComputerExecutionProcessGates()
        first, first_handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
        )
        self.assertIs(first.state, PhysicalResourceGateAcquireState.ACQUIRED)

        alias, alias_handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
        )
        distinct, distinct_handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_B,
            operation_id=_operation_id(),
        )
        self.assertIs(alias.state, PhysicalResourceGateAcquireState.BUSY)
        self.assertIs(distinct.state, PhysicalResourceGateAcquireState.ACQUIRED)
        alias_handoff.close_proven_pre_t1()
        distinct_handoff.close_proven_pre_t1()
        first_handoff.close_proven_pre_t1()

    def test_namespaces_are_disjoint_and_http_precedes_physical(self) -> None:
        gates = ComputerExecutionProcessGates()
        http = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key=_PHYSICAL_LOCK_A,
        )
        physical, physical_handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
            http_idempotency_lease=http,
        )
        self.assertIs(physical.state, PhysicalResourceGateAcquireState.ACQUIRED)

        http.close()
        with self.assertRaises(ComputerExecutionProcessGateError) as captured:
            gates.acquire_http_idempotency(
                scope=_scope(),
                idempotency_key="inverse-order",
            )
        self.assertEqual(
            captured.exception.code,
            ComputerExecutionProcessGateErrorCode.ORDER_VIOLATION,
        )
        physical_handoff.close_proven_pre_t1()

    def test_reentrant_http_acquisition_is_rejected_without_deadlock(self) -> None:
        gates = ComputerExecutionProcessGates()
        lease = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="reentrant",
        )
        with self.assertRaises(ComputerExecutionProcessGateError) as captured:
            gates.acquire_http_idempotency(
                scope=_scope(),
                idempotency_key="reentrant",
            )
        self.assertEqual(
            captured.exception.code,
            ComputerExecutionProcessGateErrorCode.REENTRANT_ACQUISITION,
        )
        lease.close()

    def test_same_thread_fresh_context_is_reentrant_without_waiting(self) -> None:
        gates = ComputerExecutionProcessGates()
        lease = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="same-thread-fresh-context",
        )
        condition = object.__getattribute__(gates, "_condition")
        fresh_context = Context()

        with (
            patch.object(
                condition,
                "wait",
                side_effect=AssertionError("same-thread duplicate attempted to wait"),
            ),
            self.assertRaises(ComputerExecutionProcessGateError) as captured,
        ):
            fresh_context.run(
                lambda: gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key="same-thread-fresh-context",
                    timeout_seconds=1.0,
                )
            )
        self.assertEqual(
            captured.exception.code,
            ComputerExecutionProcessGateErrorCode.REENTRANT_ACQUISITION,
        )
        self.assertTrue(lease.active)
        lease.close()

    def test_inverse_order_is_rejected_when_context_moves_to_another_thread(self) -> None:
        gates = ComputerExecutionProcessGates()
        context = Context()
        physical, physical_handoff = context.run(
            lambda: _acquire_physical(
                gates,
                physical_resource_lock_id=_PHYSICAL_LOCK_A,
                operation_id=_operation_id(),
            )
        )
        self.assertIs(physical.state, PhysicalResourceGateAcquireState.ACQUIRED)
        outcomes: list[object] = []
        done = threading.Event()

        thread = threading.Thread(
            target=lambda: context.run(
                _record_thread_call,
                lambda: gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key="moved-context",
                ),
                result=outcomes,
                done=done,
            )
        )
        thread.start()
        self.assertTrue(done.wait(_THREAD_TIMEOUT_SECONDS))
        thread.join(_THREAD_TIMEOUT_SECONDS)

        self.assertEqual(len(outcomes), 1)
        self.assertIsInstance(outcomes[0], ComputerExecutionProcessGateError)
        self.assertEqual(
            outcomes[0].code,
            ComputerExecutionProcessGateErrorCode.ORDER_VIOLATION,
        )
        context.run(physical_handoff.close_proven_pre_t1)


if __name__ == "__main__":
    unittest.main()
