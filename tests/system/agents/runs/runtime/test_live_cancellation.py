from __future__ import annotations

import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import branespace.app.runtime.computer.proxy as computer_supervisor_proxy_module
import branespace.app.services.agents.runs.sequential.callbacks.computer.execution.callback as computer_callback_module
import branespace.app.services.agents.runs.sequential.callbacks.model.facts as model_facts
import branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation as live_cancellation_module
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.presenter import (
    LocalSequentialComputerOperationApprovalPresenter,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.callback import (
    SequentialAgentComputerCallback,
    SequentialComputerDeferredResult,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    create_sequential_agent_run_live_cancellation,
)
from branespace.app.services.agents.runs.sequential.execution.host.session import (
    SequentialAgentWorkerHostSession,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialCancellationResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _create_sequential_agent_live_cancellation_control_slot,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.computer_executions.sequential_operations import (
    SQLiteSequentialRunComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
    expire_sequential_run_delegation_at_access,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from tests.support.agents.sequential.runtime import sequential_runtime_fixture


class SequentialAgentLiveCancellationSystemTests(unittest.TestCase):
    def test_owner_accessor_returns_the_exact_slot_interrupt_event(self) -> None:
        cancellation = create_sequential_agent_run_live_cancellation()

        event = cancellation.interrupt_event_for_owner()
        self.assertIs(event, cancellation.interrupt_event_for_owner())
        self.assertIs(type(event), threading.Event)

        failures: list[BaseException] = []

        def access_from_nonowner() -> None:
            try:
                cancellation.interrupt_event_for_owner()
            except BaseException as error:
                failures.append(error)

        thread = threading.Thread(target=access_from_nonowner)
        thread.start()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(failures), 1)
        self.assertIsInstance(
            failures[0],
            live_cancellation_module.SequentialAgentLiveCancellationUnavailable,
        )

        slot = cancellation._claim_for_invocation()
        self.assertIs(slot._interrupt_event_from_owner(), event)
        slot._close_from_owner()
        event.set()
        with self.assertRaises(live_cancellation_module.SequentialAgentLiveCancellationUnavailable):
            slot._wait_for_interrupt_resolution_from_owner()

    def test_coordinator_passes_exact_slot_event_to_operation_presenter(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'event-identity'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                computer_approval_requirement="per_operation",
            ) as arranged,
        ):
            slot = _create_sequential_agent_live_cancellation_control_slot()
            exact_event = slot._interrupt_event_from_owner()
            observed_events: list[threading.Event | None] = []
            observed_resolutions = []

            def deny_and_capture(
                presenter: LocalSequentialComputerOperationApprovalPresenter,
                _packet: object,
            ) -> bool:
                observed_events.append(presenter._interruption_event)
                observed_resolutions.append(presenter._interrupt_resolution)
                return False

            with patch.object(
                LocalSequentialComputerOperationApprovalPresenter,
                "present",
                new=deny_and_capture,
            ):
                result = SequentialAgentRunCoordinator(_live_control_slot=slot).execute(
                    arranged.custody
                )

            self.assertEqual(len(observed_events), 1, repr(result))
            self.assertIs(observed_events[0], exact_event)
            self.assertEqual(len(observed_resolutions), 1)
            self.assertIs(observed_resolutions[0].__self__, slot)
            self.assertEqual(result.state, "failed")

    def test_owner_first_prompt_interrupt_waits_for_revocation_without_t1(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'must-not-run'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                computer_approval_requirement="per_operation",
            ) as arranged,
        ):
            cancellation = create_sequential_agent_run_live_cancellation()
            interrupt_event = cancellation.interrupt_event_for_owner()
            slot = cancellation._claim_for_invocation()
            release_control = threading.Event()
            owner_wait_entered = threading.Event()
            owner_unwound = threading.Event()
            cancellation_results = []
            thread_failures: list[BaseException] = []
            owner_blocked_observations: list[bool] = []
            slot_type = type(slot)
            exact_wait = slot_type._wait_for_interrupt_resolution_from_owner

            def request_cancellation() -> None:
                try:
                    interrupt_event.wait()
                    if not release_control.wait(timeout=10):
                        raise AssertionError("owner-first release was not published")
                    cancellation_results.append(cancellation.cancel())
                except BaseException as error:
                    thread_failures.append(error)

            def observe_owner_wait(exact_slot):
                if exact_slot is slot:
                    owner_wait_entered.set()
                return exact_wait(exact_slot)

            def interrupt_prompt(
                presenter: LocalSequentialComputerOperationApprovalPresenter,
                _packet: object,
            ) -> bool:
                if presenter._interruption_event is not interrupt_event:
                    raise AssertionError("operation presenter Event identity changed")
                interrupt_event.set()
                try:
                    presenter._raise_interrupt_resolution()
                finally:
                    owner_unwound.set()

            def release_after_owner_waits() -> None:
                try:
                    if not owner_wait_entered.wait(timeout=10):
                        raise AssertionError("owner did not enter settlement wait")
                    owner_blocked_observations.append(not owner_unwound.is_set())
                except BaseException as error:
                    thread_failures.append(error)
                finally:
                    release_control.set()

            canceller = threading.Thread(target=request_cancellation)
            releaser = threading.Thread(target=release_after_owner_waits)
            canceller.start()
            releaser.start()
            try:
                with (
                    patch.object(
                        slot_type,
                        "_wait_for_interrupt_resolution_from_owner",
                        new=observe_owner_wait,
                    ),
                    patch.object(
                        LocalSequentialComputerOperationApprovalPresenter,
                        "present",
                        new=interrupt_prompt,
                    ),
                ):
                    result = SequentialAgentRunCoordinator(_live_control_slot=slot).execute(
                        arranged.custody
                    )
            finally:
                interrupt_event.set()
                release_control.set()
                canceller.join(timeout=10)
                releaser.join(timeout=10)

            self.assertFalse(canceller.is_alive())
            self.assertFalse(releaser.is_alive())
            self.assertEqual(thread_failures, [])
            self.assertEqual(owner_blocked_observations, [True])
            self.assertEqual(len(cancellation_results), 1)
            self.assertEqual(cancellation_results[0].state, "revoked")
            self.assertEqual(
                (result.state, result.reason_code),
                ("cancelled", "operator_cancelled"),
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                approval = connection.execute(
                    """
                    SELECT state, invalidation_code
                    FROM agent_run_sequential_computer_operation_approvals
                    WHERE run_id = ?
                    """,
                    (result.run_id,),
                ).fetchone()
                move_count = connection.execute(
                    "SELECT COUNT(*) FROM moves WHERE run_id = ?",
                    (result.run_id,),
                ).fetchone()[0]
                operation_count = connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM agent_run_sequential_computer_operations
                    WHERE run_id = ?
                    """,
                    (result.run_id,),
                ).fetchone()[0]
            self.assertEqual(tuple(approval), ("invalidated", "run_cancelled"))
            self.assertEqual((move_count, operation_count), (0, 0))

    def test_cancellation_before_first_callback_revokes_and_closes_exact_run(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must-not-return'}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            slot = _create_sequential_agent_live_cancellation_control_slot()
            callback_entered = threading.Event()
            release_callback = threading.Event()
            cancellation_results: list[SequentialCancellationResult] = []
            cancellation_failures: list[BaseException] = []
            exact_seal = SequentialAgentWorkerHostSession.seal_base_blocks

            def blocked_seal(
                host: SequentialAgentWorkerHostSession,
                *,
                operation_ordinal: int,
                payload,
            ):
                callback_entered.set()
                release_callback.wait(timeout=10)
                return exact_seal(
                    host,
                    operation_ordinal=operation_ordinal,
                    payload=payload,
                )

            def cancel() -> None:
                try:
                    control = slot.wait_for_control(timeout_seconds=2)
                    if not callback_entered.wait(timeout=10):
                        raise AssertionError("first callback barrier was not reached")
                    cancellation_results.append(control.cancel(reason_code="operator_cancelled"))
                except BaseException as exc:
                    cancellation_failures.append(exc)
                finally:
                    release_callback.set()

            canceller = threading.Thread(target=cancel)
            canceller.start()
            with patch.object(
                SequentialAgentWorkerHostSession,
                "seal_base_blocks",
                blocked_seal,
            ):
                result = SequentialAgentRunCoordinator(_live_control_slot=slot).execute(
                    arranged.custody
                )
            canceller.join(timeout=10)

            self.assertFalse(canceller.is_alive())
            self.assertEqual(cancellation_failures, [])
            self.assertEqual(len(cancellation_results), 1)
            self.assertEqual(
                cancellation_results[0].state,
                "revoked",
                cancellation_results[0],
            )
            self.assertEqual(
                (result.state, result.reason_code), ("cancelled", "operator_cancelled")
            )
            self._assert_cancelled_aggregate(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                expected_move_states=(),
            )

    def test_cancellation_during_model_effect_finishes_effect_then_cancels(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    result = context.invoke_bound_model_inference(layout=base, generation={})\n"
            "    return {'schema_version': 1, 'output': list(result['output'])}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            slot = _create_sequential_agent_live_cancellation_control_slot()
            effect_entered = threading.Event()
            release_effect = threading.Event()
            cancellation_results: list[SequentialCancellationResult] = []
            cancellation_failures: list[BaseException] = []
            exact_invoke = model_facts._invoke_typed_model_inference_provider

            def blocked_invoke(*args, **kwargs):
                effect_entered.set()
                release_effect.wait(timeout=10)
                return exact_invoke(*args, **kwargs)

            def cancel() -> None:
                try:
                    control = slot.wait_for_control(timeout_seconds=2)
                    if not effect_entered.wait(timeout=10):
                        raise AssertionError("model effect barrier was not reached")
                    cancellation_results.append(control.cancel(reason_code="operator_cancelled"))
                except BaseException as exc:
                    cancellation_failures.append(exc)
                finally:
                    release_effect.set()

            canceller = threading.Thread(target=cancel)
            canceller.start()
            with patch.object(
                model_facts,
                "_invoke_typed_model_inference_provider",
                blocked_invoke,
            ):
                result = SequentialAgentRunCoordinator(_live_control_slot=slot).execute(
                    arranged.custody
                )
            canceller.join(timeout=10)

            self.assertFalse(canceller.is_alive())
            self.assertEqual(cancellation_failures, [])
            self.assertEqual(len(cancellation_results), 1)
            self.assertEqual(
                cancellation_results[0].state,
                "revoked",
                cancellation_results[0],
            )
            self.assertEqual(
                (result.state, result.reason_code), ("cancelled", "operator_cancelled")
            )
            self.assertEqual(
                arranged.model_call_log.read_text(encoding="utf-8").splitlines(),
                ["model.infer called"],
            )
            self._assert_cancelled_aggregate(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                expected_move_states=(MoveState.COMPLETED,),
            )

    def test_stale_revision_releases_attempt_for_host_shutdown(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must-not-return'}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            slot = _create_sequential_agent_live_cancellation_control_slot()
            callback_entered = threading.Event()
            release_callback = threading.Event()
            cancellation_results: list[SequentialCancellationResult] = []
            cancellation_failures: list[BaseException] = []
            exact_seal = SequentialAgentWorkerHostSession.seal_base_blocks

            def blocked_seal(
                host: SequentialAgentWorkerHostSession,
                *,
                operation_ordinal: int,
                payload,
            ):
                callback_entered.set()
                release_callback.wait(timeout=10)
                return exact_seal(
                    host,
                    operation_ordinal=operation_ordinal,
                    payload=payload,
                )

            def cancel() -> None:
                try:
                    control = slot.wait_for_control(timeout_seconds=2)
                    if not callback_entered.wait(timeout=10):
                        raise AssertionError("first callback barrier was not reached")
                    with closing(
                        connect_existing_database(database_path(arranged.app_home))
                    ) as connection:
                        current_revision = connection.execute(
                            "SELECT revision FROM agent_run_sequential_delegations"
                        ).fetchone()[0]
                    cancellation_results.append(
                        control.cancel(
                            reason_code="operator_cancelled",
                            expected_delegation_revision=current_revision + 1,
                        )
                    )
                    cancellation_results.append(control.cancel(reason_code="host_shutdown"))
                except BaseException as exc:
                    cancellation_failures.append(exc)
                finally:
                    release_callback.set()

            canceller = threading.Thread(target=cancel)
            canceller.start()
            with patch.object(
                SequentialAgentWorkerHostSession,
                "seal_base_blocks",
                blocked_seal,
            ):
                result = SequentialAgentRunCoordinator(_live_control_slot=slot).execute(
                    arranged.custody
                )
            canceller.join(timeout=10)

            self.assertFalse(canceller.is_alive())
            self.assertEqual(cancellation_failures, [])
            self.assertEqual(
                [(item.state, item.reason_code) for item in cancellation_results],
                [
                    ("revision_conflict", "delegation_revision_changed"),
                    ("revoked", "host_shutdown"),
                ],
            )
            self.assertEqual((result.state, result.reason_code), ("cancelled", "host_shutdown"))
            self._assert_cancelled_aggregate(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                expected_move_states=(),
            )

    def test_computer_t1_and_cancellation_have_two_serialized_orders(self) -> None:
        for cancellation_first in (True, False):
            with self.subTest(cancellation_first=cancellation_first):
                self._run_computer_cancellation_order(cancellation_first=cancellation_first)

    @unittest.skipUnless(
        computer_supervisor_proxy_module._OPERATION_CANCELLATION_SIGNAL is not None,
        "provider cancellation requires POSIX SIGUSR1",
    )
    def test_expired_in_flight_computer_cancellation_signals_and_retains_t2(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'expired-cancel'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                computer_allowance=2,
                computer_cancel_response_on_signal=True,
            ) as arranged,
        ):
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                delegation_id = connection.execute(
                    "SELECT delegation_id FROM agent_run_sequential_delegations"
                ).fetchone()[0]
            slot = _create_sequential_agent_live_cancellation_control_slot()
            effect_entered = threading.Event()
            expiry_committed = threading.Event()
            cancellation_results: list[SequentialCancellationResult] = []
            cancellation_failures: list[BaseException] = []
            expired_observations: list[tuple[object, ...]] = []
            cancellation_operation_ids: list[str] = []
            cancellation_signal_results: list[bool] = []
            materialized_results: list[SequentialComputerDeferredResult] = []
            expires_at = arranged.computer_plan.payload["delegation_expires_at"]
            if type(delegation_id) is not str or type(expires_at) is not str:
                raise AssertionError("sequential cancellation fixture identity is invalid")
            exact_invoke = ComputerResourceOperationHandoff.invoke
            exact_request_cancellation = (
                SequentialAgentComputerCallback.request_active_operation_cancellation
            )
            exact_materialize = SequentialComputerDeferredResult.materialize_for_callback_delivery
            exact_computer_timestamp = computer_callback_module._utc_timestamp

            def computer_timestamp() -> str:
                return expires_at if expiry_committed.is_set() else exact_computer_timestamp()

            def blocked_invoke(handoff, *args, **kwargs):
                effect_entered.set()
                return exact_invoke(handoff, *args, **kwargs)

            def observed_request_cancellation(callback, *, operation_id):
                cancellation_operation_ids.append(operation_id)
                signalled = exact_request_cancellation(
                    callback,
                    operation_id=operation_id,
                )
                cancellation_signal_results.append(signalled)
                return signalled

            def observed_materialize(deferred):
                materialized_results.append(deferred)
                return exact_materialize(deferred)

            def cancel() -> None:
                try:
                    control = slot.wait_for_control(timeout_seconds=2)
                    if not effect_entered.wait(timeout=10):
                        raise AssertionError("computer effect barrier was not reached")
                    with closing(
                        connect_existing_database(database_path(arranged.app_home))
                    ) as connection:
                        transactions = SQLiteUnitOfWork(connection)
                        delegations = SQLiteSequentialRunDelegationStore(
                            connection,
                            transactions=transactions,
                        )
                        active = delegations.get(delegation_id)
                        if (
                            active is None
                            or active.state is not SequentialRunDelegationState.ACTIVE
                            or active.active_operation_id is None
                        ):
                            raise AssertionError("active computer T1 was not durable")
                        expired = expire_sequential_run_delegation_at_access(
                            active,
                            expected_revision=active.revision,
                            observed_at=expires_at,
                        )
                        with transactions.transaction() as scope:
                            persisted = delegations.compare_and_set(
                                scope=scope,
                                expected_revision=active.revision,
                                expected_state=active.state,
                                replacement=expired,
                            )
                    expired_observations.append(
                        (
                            persisted.state,
                            persisted.revision,
                            persisted.active_operation_id,
                        )
                    )
                    expiry_committed.set()
                    cancellation_results.append(control.cancel(reason_code="operator_cancelled"))
                except BaseException as exc:
                    cancellation_failures.append(exc)

            canceller = threading.Thread(target=cancel)
            canceller.start()
            with (
                patch.object(
                    computer_callback_module,
                    "_utc_timestamp",
                    new=computer_timestamp,
                ),
                patch.object(live_cancellation_module, "_now", return_value=expires_at),
                patch.object(
                    ComputerResourceOperationHandoff,
                    "invoke",
                    new=blocked_invoke,
                ),
                patch.object(
                    SequentialAgentComputerCallback,
                    "request_active_operation_cancellation",
                    new=observed_request_cancellation,
                ),
                patch.object(
                    SequentialComputerDeferredResult,
                    "materialize_for_callback_delivery",
                    new=observed_materialize,
                ),
            ):
                result = SequentialAgentRunCoordinator(_live_control_slot=slot).execute(
                    arranged.custody
                )
            canceller.join(timeout=10)

            self.assertFalse(canceller.is_alive())
            self.assertEqual(cancellation_failures, [])
            self.assertEqual(len(cancellation_results), 1)
            self.assertEqual(cancellation_results[0].state, "revoked")
            self.assertEqual(
                (result.state, result.reason_code),
                ("cancelled", "operator_cancelled"),
            )
            self.assertEqual(len(expired_observations), 1)
            expired_state, expired_revision, expired_operation_id = expired_observations[0]
            self.assertIs(expired_state, SequentialRunDelegationState.EXPIRED)
            self.assertEqual(expired_revision, 3)
            self.assertEqual(cancellation_operation_ids, [expired_operation_id])
            self.assertEqual(cancellation_signal_results, [True])
            self.assertEqual(materialized_results, [])

            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                delegation = SQLiteSequentialRunDelegationStore(connection).get(delegation_id)
                moves = SQLiteRuntimeStore(connection).list_moves_for_run(result.run_id)
                operation = SQLiteSequentialRunComputerExecutionStore(connection).get_operation(
                    expired_operation_id
                )
                reservations = connection.execute(
                    "SELECT COUNT(*) FROM computer_execution_physical_resource_reservations"
                ).fetchone()[0]
            self.assertIsNotNone(delegation)
            self.assertIsNotNone(operation)
            assert delegation is not None and operation is not None
            self.assertIs(delegation.state, SequentialRunDelegationState.CLOSED)
            self.assertEqual(delegation.revision, 6)
            self.assertIs(
                delegation.terminal_reason,
                SequentialRunDelegationTerminalReason.RUN_CANCELLED,
            )
            self.assertEqual(tuple(move.state for move in moves), (MoveState.COMPLETED,))
            self.assertEqual(operation.state.value, "terminal_recorded")
            self.assertEqual(operation.provider_outcome, "cancelled")
            self.assertEqual(reservations, 0)

    def _run_computer_cancellation_order(self, *, cancellation_first: bool) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'cancel-race'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                computer_allowance=2,
                computer_cancel_response_on_signal=not cancellation_first,
            ) as arranged,
        ):
            slot = _create_sequential_agent_live_cancellation_control_slot()
            callback_entered = threading.Event()
            effect_entered = threading.Event()
            release_owner = threading.Event()
            cancellation_results: list[SequentialCancellationResult] = []
            cancellation_failures: list[BaseException] = []
            durable_observations: list[tuple[object, ...]] = []
            cancellation_operation_ids: list[str] = []
            provider_call_count = 0
            exact_execute = SequentialAgentWorkerHostSession.execute_bound_computer
            exact_invoke = ComputerResourceOperationHandoff.invoke
            exact_request_cancellation = (
                SequentialAgentComputerCallback.request_active_operation_cancellation
            )

            def blocked_execute(host, *, operation_ordinal, payload):
                callback_entered.set()
                if not release_owner.wait(timeout=10):
                    raise AssertionError("computer pre-T1 barrier was not released")
                return exact_execute(
                    host,
                    operation_ordinal=operation_ordinal,
                    payload=payload,
                )

            def blocked_invoke(handoff, *args, **kwargs):
                nonlocal provider_call_count
                provider_call_count += 1
                effect_entered.set()
                return exact_invoke(handoff, *args, **kwargs)

            def observed_request_cancellation(callback, *, operation_id):
                cancellation_operation_ids.append(operation_id)
                return exact_request_cancellation(
                    callback,
                    operation_id=operation_id,
                )

            def cancel() -> None:
                try:
                    control = slot.wait_for_control(timeout_seconds=2)
                    barrier = callback_entered if cancellation_first else effect_entered
                    if not barrier.wait(timeout=10):
                        raise AssertionError("computer cancellation barrier was not reached")
                    cancellation = control.cancel(reason_code="operator_cancelled")
                    cancellation_results.append(cancellation)
                    with closing(
                        connect_existing_database(database_path(arranged.app_home))
                    ) as connection:
                        delegation = connection.execute(
                            """
                            SELECT state, revision, active_operation_id
                            FROM agent_run_sequential_delegations
                            """
                        ).fetchone()
                        moves = connection.execute(
                            "SELECT state FROM moves ORDER BY sequence"
                        ).fetchall()
                        operations = connection.execute(
                            """
                            SELECT operation_id, state
                            FROM agent_run_sequential_computer_operations
                            ORDER BY move_sequence
                            """
                        ).fetchall()
                        reservations = connection.execute(
                            """
                            SELECT COUNT(*)
                            FROM computer_execution_physical_resource_reservations
                            """
                        ).fetchone()[0]
                    durable_observations.append(
                        (
                            tuple(delegation),
                            tuple(tuple(row) for row in moves),
                            tuple(tuple(row) for row in operations),
                            reservations,
                        )
                    )
                except BaseException as exc:
                    cancellation_failures.append(exc)
                finally:
                    if cancellation_first:
                        release_owner.set()

            canceller = threading.Thread(target=cancel)
            canceller.start()
            if cancellation_first:
                with (
                    patch.object(
                        SequentialAgentWorkerHostSession,
                        "execute_bound_computer",
                        blocked_execute,
                    ),
                    patch.object(
                        ComputerResourceOperationHandoff,
                        "invoke",
                        autospec=True,
                    ) as provider_invoke,
                    patch.object(
                        SequentialAgentComputerCallback,
                        "request_active_operation_cancellation",
                        new=observed_request_cancellation,
                    ),
                ):
                    result = SequentialAgentRunCoordinator(_live_control_slot=slot).execute(
                        arranged.custody
                    )
                provider_invoke.assert_not_called()
            else:
                with (
                    patch.object(
                        ComputerResourceOperationHandoff,
                        "invoke",
                        new=blocked_invoke,
                    ),
                    patch.object(
                        SequentialAgentComputerCallback,
                        "request_active_operation_cancellation",
                        new=observed_request_cancellation,
                    ),
                ):
                    result = SequentialAgentRunCoordinator(_live_control_slot=slot).execute(
                        arranged.custody
                    )
            canceller.join(timeout=10)

            self.assertFalse(canceller.is_alive())
            self.assertEqual(cancellation_failures, [])
            self.assertEqual(len(cancellation_results), 1)
            self.assertEqual(
                cancellation_results[0].state,
                "revoked",
                cancellation_results[0],
            )
            self.assertEqual(
                (result.state, result.reason_code),
                ("cancelled", "operator_cancelled"),
            )
            self.assertEqual(len(durable_observations), 1)
            delegation, moves, operations, reservations = durable_observations[0]
            if cancellation_first:
                self.assertEqual(delegation, ("revoked", 2, None))
                self.assertEqual((moves, operations, reservations), ((), (), 0))
                self.assertEqual(provider_call_count, 0)
                self.assertEqual(cancellation_operation_ids, [])
                expected_move_states = ()
            else:
                self.assertEqual(delegation[0], "revoked")
                self.assertIn(delegation[1], (3, 4))
                if delegation[2] is None:
                    self.assertEqual(moves, ((MoveState.COMPLETED.value,),))
                    self.assertEqual(len(operations), 1)
                    self.assertEqual(operations[0][1], "terminal_recorded")
                    self.assertEqual(reservations, 0)
                else:
                    self.assertEqual(delegation[1], 3)
                    self.assertEqual(moves, ((MoveState.RUNNING.value,),))
                    self.assertEqual(operations, ((delegation[2], "intent_recorded"),))
                    self.assertEqual(reservations, 1)
                self.assertEqual(provider_call_count, 1)
                self.assertEqual(cancellation_operation_ids, [operations[0][0]])
                expected_move_states = (MoveState.COMPLETED,)
            self._assert_cancelled_aggregate(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                expected_move_states=expected_move_states,
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                final_operations = connection.execute(
                    """
                    SELECT state
                    FROM agent_run_sequential_computer_operations
                    ORDER BY move_sequence
                    """
                ).fetchall()
                final_reservations = connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM computer_execution_physical_resource_reservations
                    """
                ).fetchone()[0]
            self.assertEqual(
                tuple(tuple(row) for row in final_operations),
                () if cancellation_first else (("terminal_recorded",),),
            )
            self.assertEqual(final_reservations, 0)

    def _assert_cancelled_aggregate(
        self,
        app_home: Path,
        *,
        job_id: str,
        run_id: str,
        expected_move_states: tuple[MoveState, ...],
    ) -> None:
        with closing(connect_existing_database(database_path(app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            job = runtime.get_job(job_id)
            run = runtime.get_run(run_id)
            moves = runtime.list_moves_for_run(run_id)
        self.assertIsNotNone(job)
        self.assertIsNotNone(run)
        assert job is not None and run is not None
        metadata = validate_sequential_agent_run_job_metadata(job.payload)
        with closing(connect_existing_database(database_path(app_home))) as connection:
            delegation = SQLiteSequentialRunDelegationStore(connection).get(
                metadata["delegation_id"]
            )
        self.assertIs(job.state, JobState.CANCELLED)
        self.assertIs(run.state, RunState.CANCELLED)
        self.assertEqual(tuple(move.state for move in moves), expected_move_states)
        self.assertIsNotNone(delegation)
        assert delegation is not None
        self.assertIs(delegation.state, SequentialRunDelegationState.CLOSED)
        self.assertIs(
            delegation.terminal_reason,
            SequentialRunDelegationTerminalReason.RUN_CANCELLED,
        )


if __name__ == "__main__":
    unittest.main()
