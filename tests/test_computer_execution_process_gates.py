from __future__ import annotations

import gc
import os
import pickle
import signal
import threading
import time
import unittest
from contextlib import suppress
from contextvars import Context
from unittest.mock import patch
from uuid import uuid4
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
from branespace.kernel.domain.command_idempotency import CommandIdempotencyScope

_THREAD_TIMEOUT_SECONDS = 3.0
_PHYSICAL_LOCK_A = f"sha256:{'a' * 64}"
_PHYSICAL_LOCK_B = f"sha256:{'b' * 64}"


def _scope(*, authority_scope: str = "scope-a") -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name="computer.executions.execute",
        command_origin="local.http",
        authority_scope=authority_scope,
        profile_namespace="computer.execute.direct_supervised.v1",
    )


def _operation_id() -> str:
    return str(uuid4())


def _acquire_physical(
    gates: ComputerExecutionProcessGates,
    *,
    physical_resource_lock_id: str,
    operation_id: str,
    http_idempotency_lease: object | None = None,
    claim: bool = True,
) -> tuple[object, PhysicalResourceGateOperationHandoff]:
    handoff = PhysicalResourceGateOperationHandoff()
    kwargs: dict[str, object] = {
        "physical_resource_lock_id": physical_resource_lock_id,
        "operation_id": operation_id,
        "handoff": handoff,
    }
    if http_idempotency_lease is not None:
        kwargs["http_idempotency_lease"] = http_idempotency_lease
    result = gates.try_acquire_physical_resource(**kwargs)  # type: ignore[arg-type]
    if result.state is PhysicalResourceGateAcquireState.ACQUIRED and claim:
        handoff.claim()
    return result, handoff


def _record_thread_call(
    call,
    *,
    result: list[object],
    done: threading.Event,
) -> None:
    try:
        result.append(call())
    except BaseException as exc:
        result.append(exc)
    finally:
        done.set()


class ComputerExecutionProcessGateTests(unittest.TestCase):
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

    def test_shutdown_wakes_http_waiters_and_fences_new_acquisitions(self) -> None:
        gates = ComputerExecutionProcessGates()
        first = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="shutdown-key",
        )
        started = threading.Event()
        done = threading.Event()
        outcomes: list[object] = []

        def wait_for_same_key() -> None:
            started.set()
            _record_thread_call(
                lambda: gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key="shutdown-key",
                ),
                result=outcomes,
                done=done,
            )

        thread = threading.Thread(target=wait_for_same_key, context=Context())
        thread.start()
        self.assertTrue(started.wait(_THREAD_TIMEOUT_SECONDS))
        gates.begin_shutdown()
        gates.begin_shutdown()
        self.assertTrue(done.wait(_THREAD_TIMEOUT_SECONDS))
        thread.join(_THREAD_TIMEOUT_SECONDS)
        first.close()

        self.assertEqual(len(outcomes), 1)
        self.assertIsInstance(outcomes[0], ComputerExecutionProcessGateError)
        self.assertEqual(
            outcomes[0].code,
            ComputerExecutionProcessGateErrorCode.SHUTTING_DOWN,
        )
        with self.assertRaises(ComputerExecutionProcessGateError) as captured:
            gates.try_acquire_physical_resource(
                physical_resource_lock_id=_PHYSICAL_LOCK_A,
                operation_id=_operation_id(),
                handoff=PhysicalResourceGateOperationHandoff(),
            )
        self.assertEqual(
            captured.exception.code,
            ComputerExecutionProcessGateErrorCode.SHUTTING_DOWN,
        )

    def test_finish_shutdown_is_bounded_idempotent_and_poisons_unresolved_physical(self) -> None:
        gates = ComputerExecutionProcessGates()
        http = gates.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="shutdown-active",
        )
        operation_id = _operation_id()
        physical, physical_handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=operation_id,
            http_idempotency_lease=http,
        )
        self.assertIs(physical.state, PhysicalResourceGateAcquireState.ACQUIRED)

        started = time.monotonic()
        first_result = gates.finish_shutdown(timeout_seconds=0.01)
        elapsed = time.monotonic() - started
        repeated_result = gates.finish_shutdown(timeout_seconds=0.0)

        self.assertLess(elapsed, 0.5)
        self.assertIs(
            first_result.state,
            ComputerExecutionProcessGateShutdownState.INCOMPLETE,
        )
        self.assertEqual(first_result.active_http_leases, 1)
        self.assertEqual(first_result.active_physical_leases, 1)
        self.assertEqual(first_result.newly_quarantined_physical_resources, 1)
        self.assertTrue(
            gates.is_physical_resource_quarantined(physical_resource_lock_id=_PHYSICAL_LOCK_A)
        )
        self.assertEqual(
            gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A),
            operation_id,
        )
        self.assertIs(
            repeated_result.state,
            ComputerExecutionProcessGateShutdownState.INCOMPLETE,
        )
        self.assertEqual(repeated_result.active_http_leases, 1)
        self.assertEqual(repeated_result.active_physical_leases, 1)
        self.assertEqual(repeated_result.newly_quarantined_physical_resources, 0)
        physical_handoff.close_proven_pre_t1()
        http.close()
        completed_result = gates.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            completed_result.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(completed_result.active_http_leases, 0)
        self.assertEqual(completed_result.active_physical_leases, 0)
        self.assertEqual(completed_result.newly_quarantined_physical_resources, 0)
        self.assertEqual(
            gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A),
            operation_id,
        )
        self.assertIs(
            gates.finish_shutdown(timeout_seconds=0.0),
            completed_result,
        )

    def test_finish_shutdown_waits_for_owned_leases_to_close(self) -> None:
        gates = ComputerExecutionProcessGates()
        ready = threading.Event()
        release = threading.Event()
        done = threading.Event()
        outcomes: list[object] = []

        def own_and_release() -> None:
            try:
                result, handoff = _acquire_physical(
                    gates,
                    physical_resource_lock_id=_PHYSICAL_LOCK_A,
                    operation_id=_operation_id(),
                )
                self.assertIs(result.state, PhysicalResourceGateAcquireState.ACQUIRED)
                ready.set()
                release.wait(_THREAD_TIMEOUT_SECONDS)
                handoff.close_proven_pre_t1()
            except BaseException as exc:
                outcomes.append(exc)
            finally:
                done.set()

        owner = threading.Thread(target=own_and_release)
        owner.start()
        self.assertTrue(ready.wait(_THREAD_TIMEOUT_SECONDS))
        timer = threading.Timer(0.02, release.set)
        timer.start()
        result = gates.finish_shutdown(timeout_seconds=1.0)
        timer.join(_THREAD_TIMEOUT_SECONDS)
        self.assertTrue(done.wait(_THREAD_TIMEOUT_SECONDS))
        owner.join(_THREAD_TIMEOUT_SECONDS)

        self.assertEqual(outcomes, [])
        self.assertIs(
            result.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(result.active_physical_leases, 0)
        self.assertEqual(result.newly_quarantined_physical_resources, 0)

    def test_shutdown_finalizer_owner_neutrally_releases_exact_worker_custody(self) -> None:
        gates = ComputerExecutionProcessGates()
        ready = threading.Event()
        outcome: list[object] = []

        def acquire_worker_custody() -> None:
            try:
                http = gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key="retained-worker-custody",
                )
                result, handoff = _acquire_physical(
                    gates,
                    physical_resource_lock_id=_PHYSICAL_LOCK_A,
                    operation_id=_operation_id(),
                    http_idempotency_lease=http,
                )
                outcome.extend((http, result, handoff))
            except BaseException as error:
                outcome.append(error)
            finally:
                ready.set()

        worker = threading.Thread(target=acquire_worker_custody, context=Context())
        worker.start()
        self.assertTrue(ready.wait(_THREAD_TIMEOUT_SECONDS))
        worker.join(_THREAD_TIMEOUT_SECONDS)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(outcome), 3)
        self.assertFalse(any(isinstance(value, BaseException) for value in outcome))
        http, result, handoff = outcome
        self.assertIs(result.state, PhysicalResourceGateAcquireState.ACQUIRED)
        self.assertIsInstance(handoff, PhysicalResourceGateOperationHandoff)
        assert isinstance(handoff, PhysicalResourceGateOperationHandoff)

        exact_but_unissued_finalizer = object.__getattribute__(
            gates,
            "_shutdown_finalizer",
        )
        with self.assertRaises(ComputerExecutionProcessGateError) as live_attempt:
            exact_but_unissued_finalizer.close_physical_proven_pre_t1(handoff)
        self.assertEqual(
            live_attempt.exception.code,
            ComputerExecutionProcessGateErrorCode.ORDER_VIOLATION,
        )
        self.assertTrue(handoff.active)

        finalizer = gates.begin_shutdown()
        self.assertIs(gates.begin_shutdown(), finalizer)
        finalizer.close_physical_proven_pre_t1(handoff)
        finalizer.close_physical_proven_pre_t1(handoff)
        finalizer.close_http_idempotency(http)
        finalizer.close_http_idempotency(http)
        self.assertFalse(handoff.active)
        self.assertIsNone(
            gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A)
        )
        completed = gates.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            completed.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(completed.active_http_leases, 0)
        self.assertEqual(completed.active_physical_leases, 0)

    def test_shutdown_finalizer_quarantines_then_abandons_post_t1_worker_custody(
        self,
    ) -> None:
        gates = ComputerExecutionProcessGates()
        operation_id = _operation_id()
        ready = threading.Event()
        outcome: list[object] = []

        def acquire_worker_custody() -> None:
            try:
                result, handoff = _acquire_physical(
                    gates,
                    physical_resource_lock_id=_PHYSICAL_LOCK_A,
                    operation_id=operation_id,
                )
                outcome.extend((result, handoff))
            except BaseException as error:
                outcome.append(error)
            finally:
                ready.set()

        worker = threading.Thread(target=acquire_worker_custody, context=Context())
        worker.start()
        self.assertTrue(ready.wait(_THREAD_TIMEOUT_SECONDS))
        worker.join(_THREAD_TIMEOUT_SECONDS)
        self.assertEqual(len(outcome), 2)
        result, handoff = outcome
        self.assertIs(result.state, PhysicalResourceGateAcquireState.ACQUIRED)
        assert isinstance(handoff, PhysicalResourceGateOperationHandoff)

        finalizer = gates.begin_shutdown()
        finalizer.quarantine_physical_post_t1(handoff)
        finalizer.quarantine_physical_post_t1(handoff)
        self.assertEqual(
            gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A),
            operation_id,
        )
        with self.assertRaises(ComputerExecutionProcessGateError) as wrong_disposition:
            finalizer.close_physical_proven_pre_t1(handoff)
        self.assertEqual(
            wrong_disposition.exception.code,
            ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE,
        )
        incomplete = gates.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            incomplete.state,
            ComputerExecutionProcessGateShutdownState.INCOMPLETE,
        )
        self.assertEqual(incomplete.newly_quarantined_physical_resources, 0)

        finalizer.abandon_physical_post_t1(handoff)
        finalizer.abandon_physical_post_t1(handoff)
        self.assertFalse(handoff.active)
        self.assertEqual(
            gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A),
            operation_id,
        )
        self.assertIs(
            gates.finish_shutdown(timeout_seconds=0.0).state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )

    def test_shutdown_finalizer_clean_releases_confirmed_t2_worker_custody(self) -> None:
        gates = ComputerExecutionProcessGates()
        ready = threading.Event()
        outcome: list[object] = []

        def acquire_worker_custody() -> None:
            try:
                outcome.extend(
                    _acquire_physical(
                        gates,
                        physical_resource_lock_id=_PHYSICAL_LOCK_A,
                        operation_id=_operation_id(),
                    )
                )
            except BaseException as error:
                outcome.append(error)
            finally:
                ready.set()

        worker = threading.Thread(target=acquire_worker_custody, context=Context())
        worker.start()
        self.assertTrue(ready.wait(_THREAD_TIMEOUT_SECONDS))
        worker.join(_THREAD_TIMEOUT_SECONDS)
        self.assertEqual(len(outcome), 2)
        result, handoff = outcome
        self.assertIs(result.state, PhysicalResourceGateAcquireState.ACQUIRED)
        assert isinstance(handoff, PhysicalResourceGateOperationHandoff)

        finalizer = gates.begin_shutdown()
        finalizer.close_physical_after_confirmed_t2(handoff)
        finalizer.close_physical_after_confirmed_t2(handoff)
        self.assertFalse(handoff.active)
        self.assertIsNone(
            gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A)
        )

    def test_shutdown_finalizer_rejects_foreign_manager_custody(self) -> None:
        first = ComputerExecutionProcessGates()
        second = ComputerExecutionProcessGates()
        first_http = first.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="foreign-shutdown-finalizer",
        )
        first_result, first_handoff = _acquire_physical(
            first,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
            http_idempotency_lease=first_http,
        )
        self.assertIs(first_result.state, PhysicalResourceGateAcquireState.ACQUIRED)
        finalizer = second.begin_shutdown()
        with self.assertRaises(ComputerExecutionProcessGateError) as captured:
            finalizer.close_physical_proven_pre_t1(first_handoff)
        self.assertEqual(
            captured.exception.code,
            ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE,
        )
        with self.assertRaises(ComputerExecutionProcessGateError) as http_captured:
            finalizer.close_http_idempotency(first_http)
        self.assertEqual(
            http_captured.exception.code,
            ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE,
        )
        self.assertTrue(first_handoff.active)
        first_handoff.close_proven_pre_t1()
        first_http.close()

    def test_duplicate_and_foreign_close_are_strict_and_cannot_release(self) -> None:
        gates = ComputerExecutionProcessGates()
        acquired, handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
        )
        self.assertIs(acquired.state, PhysicalResourceGateAcquireState.ACQUIRED)
        outcomes: list[object] = []
        done = threading.Event()
        thread = threading.Thread(
            target=_record_thread_call,
            kwargs={
                "call": handoff.close_proven_pre_t1,
                "result": outcomes,
                "done": done,
            },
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
        self.assertTrue(handoff.active)
        handoff.close_proven_pre_t1()
        handoff.close_proven_pre_t1()
        post_close_outcomes: list[object] = []
        post_close_done = threading.Event()
        post_close_thread = threading.Thread(
            target=_record_thread_call,
            context=Context(),
            kwargs={
                "call": handoff.close_proven_pre_t1,
                "result": post_close_outcomes,
                "done": post_close_done,
            },
        )
        post_close_thread.start()
        self.assertTrue(post_close_done.wait(_THREAD_TIMEOUT_SECONDS))
        post_close_thread.join(_THREAD_TIMEOUT_SECONDS)
        self.assertEqual(len(post_close_outcomes), 1)
        self.assertIsInstance(
            post_close_outcomes[0],
            ComputerExecutionProcessGateError,
        )
        self.assertEqual(
            post_close_outcomes[0].code,
            ComputerExecutionProcessGateErrorCode.FOREIGN_OWNER,
        )

    def test_reused_thread_identity_cannot_claim_a_different_context_owner(self) -> None:
        gates = ComputerExecutionProcessGates()
        original_context = Context()
        reused_context = Context()
        with patch(
            "branespace.app.services.computer_executions.process_gates.threading.get_ident",
            return_value=77,
        ):
            acquired, handoff = original_context.run(
                lambda: _acquire_physical(
                    gates,
                    physical_resource_lock_id=_PHYSICAL_LOCK_A,
                    operation_id=_operation_id(),
                )
            )
            self.assertIs(acquired.state, PhysicalResourceGateAcquireState.ACQUIRED)
            with self.assertRaises(ComputerExecutionProcessGateError) as captured:
                reused_context.run(handoff.close_proven_pre_t1)
            self.assertEqual(
                captured.exception.code,
                ComputerExecutionProcessGateErrorCode.FOREIGN_OWNER,
            )
            self.assertTrue(handoff.active)
            original_context.run(handoff.close_proven_pre_t1)

    def test_http_lease_from_another_manager_is_rejected(self) -> None:
        first_manager = ComputerExecutionProcessGates()
        second_manager = ComputerExecutionProcessGates()
        http = first_manager.acquire_http_idempotency(
            scope=_scope(),
            idempotency_key="foreign-manager",
        )
        with self.assertRaises(ComputerExecutionProcessGateError) as captured:
            second_manager.try_acquire_physical_resource(
                physical_resource_lock_id=_PHYSICAL_LOCK_A,
                operation_id=_operation_id(),
                handoff=PhysicalResourceGateOperationHandoff(),
                http_idempotency_lease=http,
            )
        self.assertEqual(
            captured.exception.code,
            ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE,
        )
        http.close()

    def test_forked_process_copy_fails_closed(self) -> None:
        gates = ComputerExecutionProcessGates()
        with patch(
            "branespace.app.services.computer_executions.process_gates.os.getpid",
            return_value=object.__getattribute__(gates, "_process_id") + 1,
        ):
            with self.assertRaises(ComputerExecutionProcessGateError) as captured:
                gates.acquire_http_idempotency(
                    scope=_scope(),
                    idempotency_key="post-fork",
                )
            self.assertEqual(
                captured.exception.code,
                ComputerExecutionProcessGateErrorCode.FORKED_PROCESS,
            )
            with self.assertRaises(ComputerExecutionProcessGateError) as query:
                gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A)
            self.assertEqual(
                query.exception.code,
                ComputerExecutionProcessGateErrorCode.FORKED_PROCESS,
            )

    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_forked_child_rejects_before_inherited_condition_lock(self) -> None:
        gates = ComputerExecutionProcessGates()
        condition = object.__getattribute__(gates, "_condition")
        lock_held = threading.Event()
        release_lock = threading.Event()

        def hold_condition() -> None:
            with condition:
                lock_held.set()
                release_lock.wait(_THREAD_TIMEOUT_SECONDS)

        holder = threading.Thread(target=hold_condition)
        holder.start()
        self.assertTrue(lock_held.wait(_THREAD_TIMEOUT_SECONDS))
        child_pid = os.fork()
        if child_pid == 0:
            try:
                gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A)
            except ComputerExecutionProcessGateError as exc:
                os._exit(
                    0 if exc.code is ComputerExecutionProcessGateErrorCode.FORKED_PROCESS else 2
                )
            except BaseException:
                os._exit(3)
            os._exit(4)

        child_status: int | None = None
        try:
            deadline = time.monotonic() + _THREAD_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                waited_pid, status = os.waitpid(child_pid, os.WNOHANG)
                if waited_pid == child_pid:
                    child_status = status
                    break
                time.sleep(0.01)
            if child_status is None:
                os.kill(child_pid, signal.SIGKILL)
                _, child_status = os.waitpid(child_pid, 0)
                self.fail("forked child blocked on the inherited condition lock")
            self.assertEqual(os.waitstatus_to_exitcode(child_status), 0)
        finally:
            release_lock.set()
            holder.join(_THREAD_TIMEOUT_SECONDS)
            if child_status is None:
                with self.subTest(cleanup="child"):
                    with suppress(ProcessLookupError):
                        os.kill(child_pid, signal.SIGKILL)
                    with suppress(ChildProcessError):
                        os.waitpid(child_pid, 0)

        self.assertFalse(holder.is_alive())

    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_forked_handoff_and_shutdown_finalizer_cannot_touch_parent_custody(
        self,
    ) -> None:
        gates = ComputerExecutionProcessGates()
        result, handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=_operation_id(),
        )
        self.assertIs(result.state, PhysicalResourceGateAcquireState.ACQUIRED)
        finalizer = gates.begin_shutdown()
        child_pid = os.fork()
        if child_pid == 0:
            observed_codes: list[ComputerExecutionProcessGateErrorCode] = []
            for call in (
                handoff.close_proven_pre_t1,
                lambda: finalizer.close_physical_proven_pre_t1(handoff),
            ):
                try:
                    call()
                except ComputerExecutionProcessGateError as error:
                    observed_codes.append(error.code)
                except BaseException:
                    os._exit(3)
                else:
                    os._exit(4)
            os._exit(
                0
                if observed_codes
                == [
                    ComputerExecutionProcessGateErrorCode.FORKED_PROCESS,
                    ComputerExecutionProcessGateErrorCode.FORKED_PROCESS,
                ]
                else 2
            )

        _, status = os.waitpid(child_pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)
        self.assertTrue(handoff.active)
        finalizer.close_physical_proven_pre_t1(handoff)
        self.assertFalse(handoff.active)

    def test_leases_and_results_are_redacted_immutable_and_nonserializable(self) -> None:
        gates = ComputerExecutionProcessGates()
        shutdown_result = ComputerExecutionProcessGates().finish_shutdown(timeout_seconds=0.0)
        key_marker = "representation-marker"
        operation_marker = _operation_id()
        http = gates.acquire_http_idempotency(
            scope=_scope(authority_scope="authority-marker"),
            idempotency_key=key_marker,
        )
        physical, handoff = _acquire_physical(
            gates,
            physical_resource_lock_id=_PHYSICAL_LOCK_A,
            operation_id=operation_marker,
            http_idempotency_lease=http,
        )
        self.assertEqual(handoff.operation_id, operation_marker)
        handoff.quarantine_post_t1()
        self.assertEqual(
            gates.quarantined_operation_id(physical_resource_lock_id=_PHYSICAL_LOCK_A),
            operation_marker,
        )

        shutdown_finalizer = gates.begin_shutdown()
        for value in (gates, http, physical, handoff, shutdown_result, shutdown_finalizer):
            representation = repr(value)
            self.assertNotIn(key_marker, representation)
            self.assertNotIn("authority-marker", representation)
            self.assertNotIn(_PHYSICAL_LOCK_A, representation)
            self.assertNotIn(operation_marker, representation)
        for value in (http, physical, handoff, shutdown_result, shutdown_finalizer):
            with self.assertRaisesRegex(TypeError, "not serializable"):
                pickle.dumps(value)
        with self.assertRaises((AttributeError, TypeError)):
            physical.state = PhysicalResourceGateAcquireState.BUSY  # type: ignore[misc]
        with self.assertRaises((AttributeError, TypeError)):
            handoff._operation_id = _operation_id()  # type: ignore[misc]
        with self.assertRaises((AttributeError, TypeError)):
            shutdown_result.active_http_leases = 1  # type: ignore[misc]

        shutdown_finalizer.abandon_physical_post_t1(handoff)
        shutdown_finalizer.close_http_idempotency(http)

    def test_invalid_inputs_collapse_to_one_finite_non_echoing_error(self) -> None:
        gates = ComputerExecutionProcessGates()
        sensitive_marker = "not-a-canonical-lock"
        calls = (
            lambda: gates.acquire_http_idempotency(  # type: ignore[arg-type]
                scope=object(),
                idempotency_key="key",
            ),
            lambda: gates.acquire_http_idempotency(
                scope=_scope(),
                idempotency_key="",
            ),
            lambda: gates.try_acquire_physical_resource(
                physical_resource_lock_id=sensitive_marker,
                operation_id=_operation_id(),
                handoff=PhysicalResourceGateOperationHandoff(),
            ),
            lambda: gates.try_acquire_physical_resource(
                physical_resource_lock_id=_PHYSICAL_LOCK_A,
                operation_id="not-an-operation",
                handoff=PhysicalResourceGateOperationHandoff(),
            ),
            lambda: gates.finish_shutdown(timeout_seconds=float("inf")),
            lambda: gates.finish_shutdown(timeout_seconds=10**10000),
            lambda: gates.finish_shutdown(timeout_seconds=threading.TIMEOUT_MAX * 2),
        )
        for call in calls:
            with self.subTest(call=call):
                with self.assertRaises(ComputerExecutionProcessGateError) as captured:
                    call()
                self.assertEqual(
                    captured.exception.code,
                    ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT,
                )
                self.assertNotIn(sensitive_marker, str(captured.exception))
                self.assertNotIn(sensitive_marker, repr(captured.exception))


if __name__ == "__main__":
    unittest.main()
