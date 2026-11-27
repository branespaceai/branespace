"""Real selected initial consent, isolated worker and synthetic computer provider."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution import native_roles
from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval import (
    approval as ceremony,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.presenter import (
    LocalSequentialComputerOperationApprovalPresenter,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    SequentialComputerCurrentnessProof,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.computer_executions.custody.primitives import (
    PhysicalResourceGateAcquireState,
    PhysicalResourceGateOperationHandoff,
)
from branespace.app.services.governance.computer_delegation_policy import (
    inspect_computer_delegation_policy,
    replace_computer_delegation_policy,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE as INTENT,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE as TERMINAL,
)
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import test_context, test_profile
from tests.integration.agents.function_tools.storage import test_launch
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.storage.test_model import existing

WORKER = """
def handle(request, context):
    result = context.execute_bound_computer(request={
        'schema_version': 1, 'executable': '/bin/printf',
        'arguments': ['%s', 'synthetic result'],
        'cwd': context.computer_plan['approved_cwd'],
    })
    if result['response']['outcome'] != 'cancelled':
        raise RuntimeError('unexpected synthetic result')
    return {'schema_version': 1, 'output': [{'type': 'text', 'text': 'Computer checked.'}]}
"""


class SelectedComputerWorkerContract(SelectedWorkerFixture):
    consume = SelectedLaunchContract.consume

    def setup_computer(self, setup):
        write_computer = test_preparation._write_computer_plugin

        def computer_provider(root, **values):
            write_computer(root, **values)
            if "unknown_provider" in self._testMethodName:
                path = root / "sequential_computer" / "runtime.py"
                source = path.read_text()
                marker = "    return ComputerExecutionResponse.from_payload("
                self.assertEqual(source.count(marker), 1)
                path.write_text(
                    source.replace(
                        marker, "    raise RuntimeError('synthetic uncertain effect')\n" + marker
                    )
                )

        with (
            patch.object(existing, "WORKER_SOURCE", WORKER),
            patch.object(test_preparation, "_write_computer_plugin", computer_provider),
        ):
            setup(self)
        self.gates = ComputerExecutionProcessGates()
        self.addCleanup(self.gates.finish_shutdown, timeout_seconds=1)
        self.addCleanup(self.gates.begin_shutdown)

    def prepare_context(self):
        predicates = test_context.values.payloads(self.document.execution_profile)[1][
            "computer_predicates"
        ]
        if getattr(self, "operation_approval", False):
            for predicate in predicates:
                predicate["approval_requirement"] = "per_operation"
        return test_context.context.prepare_function_tool_cli_turn(
            profile=self.profile,
            computer=self.computer,
            claimed=self.turn,
            computer_predicates=predicates,
        )

    def launch(self, custody=None):
        return execute_function_tool_cli_launch(
            custody or self.consume(), computer_process_gates=self.gates
        )

    def assert_completed(self, result):
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(self.source.computer_calls.read_text(), "computer.execute called\n")
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.COMPLETED)
            moves = reader.runtime.list_moves_for_run(result.run_id)
            self.assertEqual(len(moves), 1)
            self.assertIs(moves[0].state, MoveState.COMPLETED)
            self.assertEqual(moves[0].move_type, "agent.run.computer_execution.v1")
            self.assertEqual(
                reader.computer_quarantine.list_quarantining_physical_resource_lock_ids(), ()
            )

    def test_actual_worker_completes_one_selected_computer_operation(self):
        self.assert_completed(self.launch())

    def test_busy_computer_reports_why_the_next_action_did_not_start(self):
        custody = self.consume()
        other = PhysicalResourceGateOperationHandoff()
        acquired = self.gates.try_acquire_physical_resource(
            physical_resource_lock_id=self.computer.physical_resource_lock_id,
            operation_id=str(uuid4()),
            handoff=other,
        )
        self.assertIs(acquired.state, PhysicalResourceGateAcquireState.ACQUIRED)
        other.claim()
        self.addCleanup(other.close_proven_pre_t1)
        with self.assertNoLogs("branespace.app.runtime.agent_worker.diagnostics", level="WARNING"):
            turn = execute_function_tool_cli_turn(custody, computer_process_gates=self.gates)
        self.assertEqual(
            (turn.state.value, turn.reason_code), ("failed", "computer_resource_unavailable")
        )
        self.assertIn("did not start", turn.reason)
        self.assertFalse(self.source.computer_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(turn.run_id), ())
            self.assertEqual(reader.events.list_events_by_type(event_types=(INTENT, TERMINAL)), ())

    def test_policy_change_during_resource_resolution_blocks_the_effect(self):
        custody = self.consume()
        original = SequentialComputerCurrentnessProof.prepare_computer_operation
        changed = []

        def preparing(proof, **arguments):
            catalog = type(proof._catalog)
            resolve = catalog.prepare_resource

            def resolve_then_tighten(owner, **values):
                self.assertIsNone(arguments["storage"]._phase)
                resource = resolve(owner, **values)
                current = inspect_computer_delegation_policy(storage_provider=self.provider)
                replace_computer_delegation_policy(
                    storage_provider=self.provider,
                    expected_revision=current.revision,
                    policy={**current.policy.value(), "maximum_delegation_lifetime_seconds": 1},
                    command_origin="local.http",
                )
                changed.append(True)
                return resource

            with patch.object(catalog, "prepare_resource", new=resolve_then_tighten):
                return original(proof, **arguments)

        with patch.object(
            SequentialComputerCurrentnessProof, "prepare_computer_operation", preparing
        ):
            result = self.launch(custody)
        self.assertEqual(changed, [True])
        self.assertEqual(result.state, "failed", result.reason_code)
        self.assertFalse(self.source.computer_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(result.run_id), ())
            self.assertEqual(reader.events.list_events_by_type(event_types=(INTENT, TERMINAL)), ())

    def test_operation_approval_is_consumed_by_the_actual_worker_once(self):
        self.operation_approval = True
        with patch.object(
            LocalSequentialComputerOperationApprovalPresenter, "present", return_value=True
        ) as presenter:
            result = self.launch()
        self.assert_completed(result)
        presenter.assert_called_once()
        packet = presenter.call_args.args[0]
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            approval = reader.sequential_computer_approvals.get_by_id(
                packet.plan.payload["approval_id"]
            )
            self.assertEqual(approval.state.value, "consumed")
            operation = reader.sequential_computer_operations.get_operation(
                approval.payload["operation_id"]
            )
            self.assertEqual(operation.state.value, "terminal_recorded")

    def test_operation_approval_denial_has_no_move_intent_or_effect(self):
        self.operation_approval = True
        with patch.object(
            LocalSequentialComputerOperationApprovalPresenter, "present", return_value=False
        ) as presenter:
            result = self.launch()
        self.assertEqual(result.state, "failed", result.reason_code)
        self.assertEqual(result.reason_code, "computer_operation_approval_denied")
        self.assertFalse(self.source.computer_calls.exists())
        presenter.assert_called_once()
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(result.run_id), ())
            self.assertEqual(reader.events.list_events_by_type(event_types=(INTENT, TERMINAL)), ())
            approval = reader.sequential_computer_approvals.get_by_id(
                presenter.call_args.args[0].plan.payload["approval_id"]
            )
            self.assertEqual(approval.state.value, "invalidated")
            self.assertEqual(approval.invalidation_code.value, "presenter_denied")

    def test_unanswered_approval_explains_terminal_turn_without_starting_command(self):
        self.operation_approval = True
        clock = ceremony._utc_timestamp
        deadline = None
        approval_ids = []

        def leave_unanswered(packet):
            nonlocal deadline
            approval_ids.append(packet.plan.payload["approval_id"])
            deadline = packet.plan.payload["expires_at"]
            raise ceremony._SequentialComputerOperationApprovalClassificationRequired

        with (
            patch.object(ceremony, "_utc_timestamp", side_effect=lambda: deadline or clock()),
            patch.object(
                LocalSequentialComputerOperationApprovalPresenter,
                "present",
                side_effect=leave_unanswered,
            ),
            self.assertNoLogs("branespace.app.runtime.agent_worker.diagnostics", level="WARNING"),
        ):
            turn = execute_function_tool_cli_turn(self.consume(), computer_process_gates=self.gates)
        self.assertEqual(
            (turn.state.value, turn.reason_code), ("failed", "computer_operation_approval_expired")
        )
        self.assertFalse(self.source.computer_calls.exists())
        self.assertEqual(len(approval_ids), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            approval = reader.sequential_computer_approvals.get_by_id(approval_ids[0])
            self.assertEqual(approval.state.value, "expired")
            self.assertIsNone(approval.payload["consumed_at"])
            self.assertEqual(reader.runtime.list_moves_for_run(turn.run_id), ())

    def test_unknown_provider_effect_retains_one_intent_and_quarantine(self):
        result = self.launch()
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertEqual(self.source.computer_calls.read_text(), "computer.execute called\n")
        self.assert_unsettled(result)

    def assert_unsettled(self, result, *, terminal=False):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.RUNNING)
            intents = reader.events.list_events_by_type(event_types=(INTENT,))
            self.assertEqual(len(intents), 1)
            terminals = reader.events.list_events_by_type(event_types=(TERMINAL,))
            self.assertEqual(len(terminals), int(terminal))
            operation = reader.sequential_computer_operations.get_operation(
                intents[0].payload["operation_id"]
            )
            self.assertEqual(
                operation.state.value, "terminal_recorded" if terminal else "intent_recorded"
            )
            lock_id = operation.payload["physical_resource_lock_id"]
            reservation = reader.sequential_computer_operations.get_physical_resource_reservation(
                lock_id
            )
            self.assertEqual(reservation is None, terminal)
            self.assertEqual(
                reader.computer_quarantine.list_quarantining_physical_resource_lock_ids(),
                () if terminal else (lock_id,),
            )

    def launch_with_lost_acknowledgement(self, event_type, *, launch=None):
        write = RunStorage.write
        lost = []
        target = "move.intent" if event_type == INTENT else "move.terminal"

        @contextmanager
        def uncertain(owner, operation):
            observed = ()
            with write(owner, operation) as phase:
                yield phase
                if operation == target:
                    observed = phase.session.events.list_events_by_type(
                        event_types=(event_type,),
                        limit=1,
                    )
            if observed and not lost:
                lost.append(True)
                raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        with patch.object(RunStorage, "write", uncertain):
            result = (launch or self.launch)()
        self.assertEqual(lost, [True])
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        return result

    def test_lost_t1_acknowledgement_does_not_launch_provider(self):
        result = self.launch_with_lost_acknowledgement(INTENT)
        self.assertFalse(self.source.computer_calls.exists())
        self.assert_unsettled(result)

    def test_lost_t2_acknowledgement_does_not_repeat_known_effect(self):
        result = self.launch_with_lost_acknowledgement(TERMINAL)
        self.assertEqual(self.source.computer_calls.read_text(), "computer.execute called\n")
        self.assert_unsettled(result, terminal=True)

    def test_t1_rollback_leaves_no_move_intent_or_provider_effect(self):
        write = RunStorage.write
        injected = []

        @contextmanager
        def altered(owner, operation):
            with write(owner, operation) as phase:
                if operation != "move.intent":
                    yield phase
                    return
                operations = phase.session.sequential_computer_operations
                create = operations.create_intent_operation

                def fail(**arguments):
                    create(**arguments)
                    injected.append(True)
                    raise RuntimeError("synthetic T1 rollback")

                with patch.object(operations, "create_intent_operation", fail):
                    yield phase

        with patch.object(RunStorage, "write", altered):
            result = self.launch()
        self.assertEqual(injected, [True])
        self.assertEqual(result.state, "failed", result.reason_code)
        self.assertFalse(self.source.computer_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(result.run_id), ())
            self.assertEqual(reader.events.list_events_by_type(event_types=(INTENT, TERMINAL)), ())


class SQLiteComputerWorkerTests(SelectedComputerWorkerContract, unittest.TestCase):
    def setUp(self):
        self.setup_computer(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLComputerWorkerTests(SelectedComputerWorkerContract, unittest.TestCase):
    def setUp(self):
        self.setup_computer(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_callback_composition_rejects_foreign_history(self):
        compose = native_roles._compose_sequential_computer_callback

        def altered(**values):
            history = values["expected_history"]
            identity = replace(history.identity, history_id=str(uuid4()))
            values["expected_history"] = replace(
                history, identity=identity, history_id=identity.history_id
            )
            return compose(**values)

        with patch.object(native_roles, "_compose_sequential_computer_callback", altered):
            result = self.launch()
        self.assertEqual(result.state, "outcome_unknown")
        self.assertFalse(self.source.computer_calls.exists())

    def test_callback_composition_rejects_foreign_event_participant(self):
        compose = native_roles._compose_sequential_computer_callback

        def altered(**values):
            other = self.enterContext(self.reopen().session())
            return compose(**(values | {"events": other.events}))

        with patch.object(native_roles, "_compose_sequential_computer_callback", altered):
            result = self.launch()
        self.assertEqual(result.state, "outcome_unknown")
        self.assertFalse(self.source.computer_calls.exists())


class _NativeComputerWorkerFixture(SelectedComputerWorkerContract, _NativeFactsFixture):
    def setUp(self):
        self.setup_computer(_NativeFactsFixture.setup_selected_fixture)


class MySQLComputerWorkerTests(_NativeComputerWorkerFixture, test_launch.MySQLRestoreFixture):
    fixture_type = test_launch.MySQLRestoreFixture
    reopen = test_launch.MySQLLaunchTests.reopen


class OracleComputerWorkerTests(_NativeComputerWorkerFixture, test_launch.OracleRestoreFixture):
    fixture_type = test_launch.OracleRestoreFixture


class SQLServerComputerWorkerTests(
    _NativeComputerWorkerFixture, test_launch.SQLServerRestoreFixture
):
    fixture_type = test_launch.SQLServerRestoreFixture
