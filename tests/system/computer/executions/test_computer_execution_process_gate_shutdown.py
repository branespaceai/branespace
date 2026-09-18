from __future__ import annotations

import os
import pickle
import signal
import threading
import time
import unittest
from contextlib import suppress
from contextvars import Context
from unittest.mock import patch

from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGateError,
    ComputerExecutionProcessGateErrorCode,
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownState,
    PhysicalResourceGateAcquireState,
    PhysicalResourceGateOperationHandoff,
)
from tests.support.computer.supervision.gates import (
    _PHYSICAL_LOCK_A,
    _THREAD_TIMEOUT_SECONDS,
    _acquire_physical,
    _operation_id,
    _record_thread_call,
    _scope,
)


class ComputerExecutionProcessGateTests(unittest.TestCase):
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
            "branespace.app.services.computer_executions.custody.gates.threading.get_ident",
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
            "branespace.app.services.computer_executions.custody.gates.os.getpid",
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
