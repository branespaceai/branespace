"""Real selected cancellation across independent caller and worker transactions."""

import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from threading import Event, get_ident
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
    FunctionToolSessionUnavailable,
)
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
    SelectedFunctionToolCurrentness,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.presenter import (
    LocalSequentialComputerOperationApprovalPresenter,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.callback import (
    SequentialAgentComputerCallback,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SequentialExecutionLifecycleCurrentnessPhase as Phase,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle import live_cancellation
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    SequentialAgentLiveCancellationUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.tools.execution.local import LocalFunctionToolExecutor
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.native_storage.test_computer import (
    INTENT,
    TERMINAL,
    WORKER,
    SelectedComputerWorkerContract,
)
from tests.integration.agents.function_tools.storage import test_launch
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.storage.test_model import existing
from tools.repository.repository_paths import REPOSITORY_ROOT


class SelectedCancellationContract(SelectedWorkerFixture):
    consume = SelectedLaunchContract.consume
    prepare_context = SelectedComputerWorkerContract.prepare_context

    def setup_cancellation(self, setup):
        if self._testMethodName == "test_stored_request_preserves_unknown_provider_quarantine":
            return SelectedComputerWorkerContract.setup_computer(self, setup)
        write = test_preparation._write_computer_plugin

        def cancellable_provider(root, **values):
            write(root, **(values | {"cancel_response_on_signal": True}))
            path = root / "sequential_computer" / "runtime.py"
            source = path.read_text()
            marker = "    while not context.cancellation_requested():"
            self.assertEqual(source.count(marker), 1)
            source = source.replace(
                marker,
                "    deadline = time.monotonic() + 15\n"
                "    while not context.cancellation_requested() and time.monotonic() < deadline:",
            )
            if "unknown_provider" in self._testMethodName:
                source = source.replace(
                    "    return ComputerExecutionResponse.from_payload(",
                    "    raise RuntimeError('synthetic uncertain cancelled effect')\n"
                    "    return ComputerExecutionResponse.from_payload(",
                )
            path.write_text(source)

        with (
            patch.object(existing, "WORKER_SOURCE", WORKER),
            patch.object(test_preparation, "_write_computer_plugin", cancellable_provider),
        ):
            setup(self)
        self.gates = ComputerExecutionProcessGates()
        self.addCleanup(self.gates.finish_shutdown, timeout_seconds=1)
        self.addCleanup(self.gates.begin_shutdown)

    def request_turn_cancellation(self, turn):
        with closing(
            AgentSessionService(
                app_home=self.home,
                plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
                storage_provider=self.reopen(),
            )
        ) as service:
            return service.cancel_turn(
                session_id=turn.conversation_id,
                turn_id=turn.turn_id,
                command_origin="local.cli",
                authority_scope=f"app_home:{self.home}",
                idempotency_key=str(uuid4()),
            )

    def cancel_once(self, control, turn):
        self.request_turn_cancellation(turn)
        result = control.cancel(reason_code="operator_cancelled")
        self.assertEqual(result.state, "revoked", result.reason_code)
        with self.assertRaises(SequentialAgentLiveCancellationUnavailable):
            control.cancel(reason_code="operator_cancelled")
        return result

    def run_cancellation(self, attempt=None, *, awaiting_review=None):
        custody = self.consume()
        ready, finished, controls = Event(), Event(), []
        signal = SequentialAgentComputerCallback.request_active_operation_cancellation
        self.signals = []
        cleanup = LocalFunctionToolExecutor.close
        cleaned = []

        def cleanup_on_owner(executor):
            self.assertEqual(get_ident(), executor._thread)
            cleanup(executor)
            cleaned.append(executor)

        def signalled(owner, *, operation_id):
            self.signals.append(operation_id)
            return signal(owner, operation_id=operation_id)

        def publish(control):
            controls.append(control)
            ready.set()

        def cancel():
            self.assertTrue(ready.wait(20), "control publication timed out")
            self.assertEqual(len(controls), 1, "launch did not publish cancellation control")
            deadline = time.monotonic() + 20
            while not (
                self.source.computer_calls.exists()
                if awaiting_review is None
                else awaiting_review.is_set()
            ):
                self.assertFalse(finished.is_set(), "worker returned before computer dispatch")
                self.assertLess(time.monotonic(), deadline, "provider dispatch timed out")
                time.sleep(0.01)
            return (self.cancel_once if attempt is None else attempt)(controls[0], custody._turn)

        with (
            patch.object(LocalFunctionToolExecutor, "close", cleanup_on_owner),
            patch.object(
                SequentialAgentComputerCallback,
                "request_active_operation_cancellation",
                signalled,
            ),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            request = pool.submit(cancel)
            try:
                terminal = execute_function_tool_cli_launch(
                    custody, computer_process_gates=self.gates, live_control_ready=publish
                )
            finally:
                finished.set()
                ready.set()
            cancellation = request.result(timeout=25)
        self.assertTrue(cleaned, "typed executor was not cleaned up")
        self.assertTrue(all(item._closed and not item._prepared for item in cleaned))
        return terminal, cancellation

    def test_actual_worker_cancellation_settles_one_operation_without_replay(self):
        terminal, cancellation = self.run_cancellation()
        self.assertEqual(cancellation.state, "revoked", cancellation.reason_code)
        self.assert_cancelled(terminal)

    def test_live_cancellation_consumes_its_acquired_turn_facts(self):
        lifecycle = SelectedFunctionToolCurrentness.lifecycle
        require_turn = FunctionToolRunCurrentness._require_turn_current
        acquired, consumed = [], []

        def inspect(selected, source, **values):
            status, rows = lifecycle(selected, source, **values)
            if (
                selected is not source._selected
                and values["phase"] is Phase.CANCELLATION_TRANSACTION
                and rows is not None
            ):
                acquired.append((selected, values["storage_phase"], rows))
            return status, rows

        def validate(source, **values):
            selected = values.get("persistence")
            if selected is not None and selected is not source._selected:
                self.assertTrue(acquired, "cancellation has no acquired private turn")
                owner, phase, rows = acquired[-1]
                self.assertIs(selected, owner)
                self.assertIs(values["phase"], phase)
                self.assertIs(values.get("rows"), rows)
                consumed.append(rows)
            return require_turn(source, **values)

        with (
            patch.object(SelectedFunctionToolCurrentness, "lifecycle", inspect),
            patch.object(FunctionToolRunCurrentness, "_require_turn_current", validate),
        ):
            self.assert_cancelled(self.run_cancellation()[0])
        self.assertTrue(consumed)
        self.assertEqual(len(consumed), len(acquired))

    def assert_cancelled(self, terminal):
        self.assertEqual(terminal.state, "cancelled", terminal.reason_code)
        self.assertEqual(len(self.signals), 1)
        self.assertEqual(self.source.computer_calls.read_text(), "computer.execute called\n")
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(terminal.run_id).state, RunState.CANCELLED)
            moves = reader.runtime.list_moves_for_run(terminal.run_id)
            self.assertEqual(len(moves), 1)
            self.assertIs(moves[0].state, MoveState.COMPLETED)
            self.assertEqual(len(reader.events.list_events_by_type(event_types=(INTENT,))), 1)
            self.assertEqual(len(reader.events.list_events_by_type(event_types=(TERMINAL,))), 1)
            self.assertEqual(
                reader.computer_quarantine.list_quarantining_physical_resource_lock_ids(), ()
            )

    def test_missing_durable_request_sends_no_signal_then_explicit_request_can_cancel(self):
        def attempt(control, turn):
            refused = control.cancel(reason_code="operator_cancelled")
            self.assertEqual(refused.state, "unavailable", refused.reason_code)
            self.assertEqual(self.signals, [])
            return self.cancel_once(control, turn)

        self.assert_cancelled(self.run_cancellation(attempt)[0])

    def test_stale_revision_sends_no_signal_then_exact_revision_can_cancel(self):
        def attempt(control, turn):
            self.request_turn_cancellation(turn)
            refused = control.cancel(
                reason_code="operator_cancelled", expected_delegation_revision=999
            )
            self.assertEqual(refused.state, "revision_conflict", refused.reason_code)
            self.assertEqual(self.signals, [])
            return self.cancel_once(control, turn)

        self.assert_cancelled(self.run_cancellation(attempt)[0])

    def test_cancellation_inspection_has_no_terminal_authority_or_cross_thread_access(self):
        compose = live_cancellation._compose_sequential_agent_run_cancellation
        inspected = []

        def inspect(**values):
            view = values["currentness"]
            self.assertIs(type(view), live_cancellation._FunctionToolLiveCancellationCurrentness)
            source = view._source
            arguments = dict(
                job=source._job,
                run=source._run,
                delegation=source._delegation,
                storage_phase=None,
            )
            for phase in (Phase.TERMINAL_TRANSACTION, Phase.TERMINAL_READBACK):
                self.assertIs(
                    view.inspect_lifecycle_currentness(phase=phase, **arguments),
                    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                )
            self.assertIs(
                view.inspect_lifecycle_currentness(
                    phase=Phase.CANCELLATION_TRANSACTION, **arguments
                ),
                SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
            )
            with ThreadPoolExecutor(max_workers=1) as pool:
                self.assertIs(
                    pool.submit(
                        view.inspect_lifecycle_currentness,
                        phase=Phase.CANCELLATION_TRANSACTION,
                        **arguments,
                    ).result(timeout=3),
                    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                )
            with self.assertRaises(FunctionToolSessionUnavailable):
                source._for_live_cancellation(
                    host=view._host,
                    reservation=None,
                    storage=view._selected.storage,
                )
            result = compose(**values)
            self.assertIsNone(result._terminalizer)
            inspected.append(True)
            return result

        with patch.object(live_cancellation, "_compose_sequential_agent_run_cancellation", inspect):
            self.assert_cancelled(self.run_cancellation()[0])
        self.assertEqual(inspected, [True])

    def test_revocation_rollback_sends_no_signal_and_allows_a_fresh_attempt(self):
        rolled_back = []

        def attempt(control, turn):
            self.request_turn_cancellation(turn)

            original = RunStorage.write

            @contextmanager
            def failed_writer(storage, operation):
                with original(storage, operation) as phase:
                    if operation != "cancellation.revoke":
                        yield phase
                        return
                    store = phase.session.sequential_delegations
                    compare = store.compare_and_set

                    def changed(**arguments):
                        compare(**arguments)
                        rolled_back.append(True)
                        raise RuntimeError("synthetic cancellation rollback")

                    with patch.object(store, "compare_and_set", changed):
                        yield phase

            with patch.object(RunStorage, "write", failed_writer):
                refused = control.cancel(reason_code="operator_cancelled")
            self.assertEqual(refused.state, "unavailable", refused.reason_code)
            self.assertEqual(self.signals, [])
            return self.cancel_once(control, turn)

        self.assert_cancelled(self.run_cancellation(attempt)[0])
        self.assertEqual(rolled_back, [True])

    def test_lost_revocation_acknowledgement_does_not_signal_or_revoke_again(self):
        lost = []

        def attempt(control, turn):
            self.request_turn_cancellation(turn)

            original = RunStorage.write

            @contextmanager
            def lost_commit(storage, operation):
                with original(storage, operation) as phase:
                    yield phase
                if operation == "cancellation.revoke":
                    lost.append(True)
                    raise TransactionCommitOutcomeUnknownError(
                        "synthetic lost revocation acknowledgement"
                    )

            with patch.object(RunStorage, "write", lost_commit):
                result = control.cancel(reason_code="operator_cancelled")
            self.assertEqual(result.state, "outcome_unknown")
            self.assertEqual(self.signals, [])
            with self.assertRaises(SequentialAgentLiveCancellationUnavailable):
                control.cancel(reason_code="operator_cancelled")
            return result

        terminal, _ = self.run_cancellation(attempt)
        self.assertEqual(terminal.state, "outcome_unknown")
        self.assertEqual(lost, [True])
        self.assertEqual(self.signals, [])
        self.assertEqual(self.source.computer_calls.read_text(), "computer.execute called\n")
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(terminal.run_id).state, RunState.RUNNING)
            (intent,) = reader.events.list_events_by_type(event_types=(INTENT,))
            delegation = reader.sequential_delegations.get(intent.payload["delegation_id"])
            self.assertEqual(delegation.state.value, "revoked")

    def test_unknown_provider_outcome_after_signal_remains_quarantined(self):
        terminal, cancellation = self.run_cancellation()
        self.assertEqual(cancellation.state, "revoked")
        self.assertEqual(terminal.state, "outcome_unknown")
        self.assertEqual(len(self.signals), 1)
        SelectedComputerWorkerContract.assert_unsettled(self, terminal)

    def test_stored_request_preserves_unknown_provider_quarantine(self):
        custody = self.consume()
        before = []
        freeze = FunctionToolWorkerHostSession.freeze_callbacks

        def after_dispatch(host):
            if not before and self.source.computer_calls.exists():
                with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                    (intent,) = reader.events.list_events_by_type(event_types=(INTENT,))
                    before.append(
                        reader.sequential_delegations.get(intent.payload["delegation_id"])
                    )
                self.assertEqual(before[0].state.value, "quarantined")
                self.assertFalse(self.request_turn_cancellation(custody._turn).duplicate)
            return freeze(host)

        with patch.object(FunctionToolWorkerHostSession, "freeze_callbacks", after_dispatch):
            result = execute_function_tool_cli_launch(custody, computer_process_gates=self.gates)
        self.assertEqual(len(before), 1)
        self.assertEqual(self.source.computer_calls.read_text(), "computer.execute called\n")
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertIsNone(result.response)
        SelectedComputerWorkerContract.assert_unsettled(self, result)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.sequential_delegations.get(before[0].delegation_id), before[0])

    def test_pending_operation_approval_is_invalidated_without_dispatch(self):
        self.operation_approval = True
        reviewing, release = Event(), Event()
        packets = []

        def present(_presenter, packet):
            packets.append(packet)
            reviewing.set()
            self.assertTrue(release.wait(20), "cancellation did not settle during approval")
            return True

        def attempt(control, turn):
            try:
                return self.cancel_once(control, turn)
            finally:
                release.set()

        with patch.object(LocalSequentialComputerOperationApprovalPresenter, "present", present):
            terminal, _ = self.run_cancellation(attempt, awaiting_review=reviewing)
        self.assertEqual(terminal.state, "cancelled", terminal.reason_code)
        self.assertFalse(self.source.computer_calls.exists())
        self.assertEqual(self.signals, [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            approval = reader.sequential_computer_approvals.get_by_id(
                packets[0].plan.payload["approval_id"]
            )
            self.assertEqual(approval.state.value, "invalidated")
            self.assertEqual(approval.invalidation_code.value, "run_cancelled")
            self.assertEqual(reader.runtime.list_moves_for_run(terminal.run_id), ())
            self.assertEqual(reader.events.list_events_by_type(event_types=(INTENT, TERMINAL)), ())


class SQLiteCancellationTests(SelectedCancellationContract, unittest.TestCase):
    def setUp(self):
        self.setup_cancellation(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCancellationTests(SelectedCancellationContract, unittest.TestCase):
    def setUp(self):
        self.setup_cancellation(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_changed_history_is_refused_before_revocation_or_signal(self):
        prepare = FunctionToolRunCurrentness._for_live_cancellation
        reached = []

        def attempt(control, turn):
            self.request_turn_cancellation(turn)

            def changed(source, *args, **values):
                identity = replace(source._selected.history.identity, history_id=str(uuid4()))
                with patch.object(
                    source._selected,
                    "history",
                    replace(
                        source._selected.history, identity=identity, history_id=identity.history_id
                    ),
                ):
                    reached.append(True)
                    return prepare(source, *args, **values)

            with patch.object(FunctionToolRunCurrentness, "_for_live_cancellation", changed):
                refused = control.cancel(reason_code="operator_cancelled")
            self.assertEqual(refused.state, "unavailable")
            self.assertEqual(self.signals, [])
            return self.cancel_once(control, turn)

        self.assert_cancelled(self.run_cancellation(attempt)[0])
        self.assertEqual(reached, [True])

    def test_cancellation_inspection_refuses_a_foreign_transaction_participant(self):
        inspect = (
            live_cancellation._FunctionToolLiveCancellationCurrentness.inspect_lifecycle_currentness
        )
        checked = []

        def foreign_participant(view, **values):
            self.assertIsNot(view._selected.storage, view._source._selected.storage)
            phase = values["storage_phase"]
            self.assertIs(phase.owner, view._selected.storage)
            with (
                self.reopen().session() as foreign,
                patch.object(phase.session, "runtime", foreign.runtime),
            ):
                self.assertIs(inspect(view, **values), SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE)
            checked.append(True)
            return inspect(view, **values)

        with patch.object(
            live_cancellation._FunctionToolLiveCancellationCurrentness,
            "inspect_lifecycle_currentness",
            foreign_participant,
        ):
            self.assert_cancelled(self.run_cancellation()[0])
        self.assertEqual(checked, [True])

    def test_cancellation_grants_are_read_from_its_own_session(self):
        inspect = (
            live_cancellation._FunctionToolLiveCancellationCurrentness.inspect_lifecycle_currentness
        )
        checked = []
        require_grants = FunctionToolRunCurrentness._require_model_grants

        def independent(view, **values):
            thread = get_ident()

            def own_phase(source, *, phase, persistence=None, **arguments):
                if get_ident() == thread and source is view._source:
                    self.assertIs(persistence, view._selected)
                    self.assertIs(phase, values["storage_phase"])
                    self.assertIs(phase.owner, view._selected.storage)
                    self.assertIsNot(phase.owner, source._selected.storage)
                    checked.append(True)
                return require_grants(source, phase=phase, persistence=persistence, **arguments)

            with patch.object(FunctionToolRunCurrentness, "_require_model_grants", own_phase):
                result = inspect(view, **values)
            return result

        with patch.object(
            live_cancellation._FunctionToolLiveCancellationCurrentness,
            "inspect_lifecycle_currentness",
            independent,
        ):
            self.assert_cancelled(self.run_cancellation()[0])
        self.assertEqual(checked, [True])


if __name__ == "__main__":
    unittest.main()


class _NativeCancellationFixture(SelectedCancellationContract, _NativeFactsFixture):
    def setUp(self):
        self.setup_cancellation(_NativeFactsFixture.setup_selected_fixture)


class MySQLCancellationTests(_NativeCancellationFixture, test_launch.MySQLRestoreFixture):
    fixture_type = test_launch.MySQLRestoreFixture
    reopen = test_launch.MySQLLaunchTests.reopen


class OracleCancellationTests(_NativeCancellationFixture, test_launch.OracleRestoreFixture):
    fixture_type = test_launch.OracleRestoreFixture


class SQLServerCancellationTests(_NativeCancellationFixture, test_launch.SQLServerRestoreFixture):
    fixture_type = test_launch.SQLServerRestoreFixture
