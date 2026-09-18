from __future__ import annotations

import gc
import unittest
from unittest.mock import patch

from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGateError,
    ComputerExecutionProcessGateErrorCode,
    ComputerExecutionProcessGates,
    PhysicalResourceGateAcquireState,
    PhysicalResourceGateOperationHandoff,
)
from tests.support.computer.supervision.gates import (
    _PHYSICAL_LOCK_A,
    _PHYSICAL_LOCK_B,
    _acquire_physical,
    _operation_id,
    _scope,
)


class ComputerExecutionProcessGateTests(unittest.TestCase):
    def test_physical_quarantine_is_visible_before_release_and_monotonic(self) -> None:
        gates = ComputerExecutionProcessGates()
        operation_id = _operation_id()
        acquired, handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=operation_id,
        )
        self.assertIs(acquired.state, PhysicalResourceGateAcquireState.ACQUIRED)
        handoff.quarantine_post_t1()

        self.assertTrue(
            gates.is_physical_resource_quarantined(physical_resource_lock_id=_PHYSICAL_LOCK_A)
        )
        self.assertEqual(
            gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A),
            operation_id,
        )
        denied_while_active, denied_while_active_handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
        )
        self.assertIs(
            denied_while_active.state,
            PhysicalResourceGateAcquireState.QUARANTINED,
        )
        denied_while_active_handoff.close_proven_pre_t1()
        handoff.abandon_post_t1()
        denied_after_release, denied_after_release_handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
        )
        self.assertIs(
            denied_after_release.state,
            PhysicalResourceGateAcquireState.QUARANTINED,
        )
        denied_after_release_handoff.close_proven_pre_t1()
        self.assertEqual(
            gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A),
            operation_id,
        )

    def test_quarantine_provenance_preserves_the_exact_first_operation(self) -> None:
        gates = ComputerExecutionProcessGates()
        first_operation_id = _operation_id()
        later_operation_id = _operation_id()
        acquired, handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=first_operation_id,
        )
        self.assertIs(acquired.state, PhysicalResourceGateAcquireState.ACQUIRED)
        handoff.quarantine_post_t1()
        handoff.abandon_post_t1()

        denied, denied_handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=later_operation_id,
        )
        self.assertIs(denied.state, PhysicalResourceGateAcquireState.QUARANTINED)
        denied_handoff.close_proven_pre_t1()
        self.assertEqual(
            gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A),
            first_operation_id,
        )
        representation = repr(gates)
        self.assertNotIn(_PHYSICAL_LOCK_A, representation)
        self.assertNotIn(first_operation_id, representation)
        self.assertNotIn(later_operation_id, representation)

    def test_explicit_and_unresolved_abandonment_quarantine_and_release(self) -> None:
        for explicit in (True, False):
            with self.subTest(explicit=explicit):
                gates = ComputerExecutionProcessGates()
                operation_id = _operation_id()
                acquired, handoff = _acquire_physical(
                    gates,
                    physical_resource_lock_id=_PHYSICAL_LOCK_A,
                    operation_id=operation_id,
                )
                self.assertIs(acquired.state, PhysicalResourceGateAcquireState.ACQUIRED)
                if explicit:
                    handoff.quarantine_post_t1()
                    handoff.abandon_post_t1()
                else:
                    del handoff
                    gc.collect()

                self.assertTrue(
                    gates.is_physical_resource_quarantined(
                        physical_resource_lock_id=_PHYSICAL_LOCK_A
                    )
                )
                self.assertEqual(
                    gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A),
                    operation_id,
                )
                denied, denied_handoff = _acquire_physical(
                    gates,
                    physical_resource_lock_id=_PHYSICAL_LOCK_A,
                    operation_id=_operation_id(),
                )
                self.assertIs(
                    denied.state,
                    PhysicalResourceGateAcquireState.QUARANTINED,
                )
                denied_handoff.close_proven_pre_t1()

    def test_explicit_post_t1_abandonment_requires_quarantine_first(self) -> None:
        gates = ComputerExecutionProcessGates()
        operation_id = _operation_id()
        result, handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=operation_id,
        )
        self.assertIs(result.state, PhysicalResourceGateAcquireState.ACQUIRED)
        with self.assertRaises(ComputerExecutionProcessGateError) as captured:
            handoff.abandon_post_t1()
        self.assertEqual(
            captured.exception.code,
            ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE,
        )
        handoff.quarantine_post_t1()
        handoff.abandon_post_t1()

        self.assertFalse(handoff.active)
        self.assertTrue(
            gates.is_physical_resource_quarantined(physical_resource_lock_id=_PHYSICAL_LOCK_A)
        )
        self.assertEqual(
            gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A),
            operation_id,
        )

    def test_physical_call_to_store_base_exception_retains_cleanable_handoff(self) -> None:
        class InjectedAbort(BaseException):
            pass

        gates = ComputerExecutionProcessGates()
        handoff = PhysicalResourceGateOperationHandoff()
        operation_id = _operation_id()

        def abort_before_result_store(value: object) -> None:
            del value
            raise InjectedAbort

        with self.assertRaises(InjectedAbort):
            abort_before_result_store(
                gates.try_acquire_physical_resource(
                    physical_resource_lock_id=_PHYSICAL_LOCK_A,
                    operation_id=operation_id,
                    handoff=handoff,
                )
            )

        self.assertTrue(handoff.active)
        handoff.close_proven_pre_t1()
        self.assertFalse(handoff.active)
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

    def test_internal_acquisition_base_exception_preserves_existing_owner_custody(
        self,
    ) -> None:
        class InjectedAbort(BaseException):
            pass

        gates = ComputerExecutionProcessGates()
        first, first_handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
        )
        self.assertIs(first.state, PhysicalResourceGateAcquireState.ACQUIRED)
        second_handoff = PhysicalResourceGateOperationHandoff()
        with (
            patch.object(
                gates,
                "_publish_acquired_physical_handoff_locked",
                side_effect=InjectedAbort,
            ),
            self.assertRaises(InjectedAbort),
        ):
            gates.try_acquire_physical_resource(
                physical_resource_lock_id=_PHYSICAL_LOCK_B,
                operation_id=_operation_id(),
                handoff=second_handoff,
            )

        self.assertFalse(second_handoff.active)
        second_handoff.close_proven_pre_t1()
        self.assertTrue(first_handoff.active)
        with self.assertRaises(ComputerExecutionProcessGateError) as inverse_order:
            gates.acquire_http_idempotency(
                scope=_scope(),
                idempotency_key="existing-custody-must-survive",
            )
        self.assertEqual(
            inverse_order.exception.code,
            ComputerExecutionProcessGateErrorCode.ORDER_VIOLATION,
        )
        first_handoff.close_proven_pre_t1()
        http = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="existing-custody-released",
        )
        http.close()

    def test_publication_after_mutation_base_exception_remains_explicitly_cleanable(
        self,
    ) -> None:
        class InjectedAbort(BaseException):
            pass

        gates = ComputerExecutionProcessGates()
        handoff = PhysicalResourceGateOperationHandoff()
        original_publish = object.__getattribute__(
            gates,
            "_publish_acquired_physical_handoff_locked",
        )

        def publish_then_abort(
            target: PhysicalResourceGateOperationHandoff,
        ) -> None:
            original_publish(target)
            raise InjectedAbort

        with (
            patch.object(
                gates,
                "_publish_acquired_physical_handoff_locked",
                side_effect=publish_then_abort,
            ),
            self.assertRaises(InjectedAbort),
        ):
            gates.try_acquire_physical_resource(
                physical_resource_lock_id=_PHYSICAL_LOCK_A,
                operation_id=_operation_id(),
                handoff=handoff,
            )

        self.assertFalse(handoff.active)
        handoff.close_proven_pre_t1()
        handoff.close_proven_pre_t1()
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

    def test_phase_specific_release_retries_before_and_after_slot_deletion(self) -> None:
        class InjectedAbort(BaseException):
            pass

        for disposition in ("pre_t1", "confirmed_t2", "post_t1"):
            for injection in ("before_delete", "after_delete"):
                with self.subTest(disposition=disposition, injection=injection):
                    gates = ComputerExecutionProcessGates()
                    operation_id = _operation_id()
                    result, handoff = _acquire_physical(
                        gates,
                        physical_resource_lock_id=_PHYSICAL_LOCK_A,
                        operation_id=operation_id,
                    )
                    self.assertIs(result.state, PhysicalResourceGateAcquireState.ACQUIRED)
                    if disposition == "pre_t1":
                        release = handoff.close_proven_pre_t1
                    elif disposition == "confirmed_t2":
                        release = handoff.close_after_confirmed_t2
                    else:
                        handoff.quarantine_post_t1()
                        release = handoff.abandon_post_t1

                    original_release = object.__getattribute__(
                        gates,
                        "_release_physical_slot_locked",
                    )

                    def inject_release(
                        *,
                        _injection: str = injection,
                        _original_release=original_release,
                        **kwargs: object,
                    ) -> None:
                        if _injection == "after_delete":
                            _original_release(**kwargs)  # type: ignore[arg-type]
                        raise InjectedAbort

                    with (
                        patch.object(
                            gates,
                            "_release_physical_slot_locked",
                            new=inject_release,
                        ),
                        self.assertRaises(InjectedAbort),
                    ):
                        release()

                    self.assertIs(
                        handoff.active,
                        injection == "before_delete",
                    )
                    release()
                    release()
                    self.assertFalse(handoff.active)
                    if disposition == "post_t1":
                        self.assertEqual(
                            gates.quarantined_operation_id(
                                physical_resource_lock_id=_PHYSICAL_LOCK_A
                            ),
                            operation_id,
                        )
                    else:
                        self.assertIsNone(
                            gates.quarantined_operation_id(
                                physical_resource_lock_id=_PHYSICAL_LOCK_A
                            )
                        )


if __name__ == "__main__":
    unittest.main()
