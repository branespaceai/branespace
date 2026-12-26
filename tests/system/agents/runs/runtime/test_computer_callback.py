from __future__ import annotations

import tempfile
import threading
import unittest
from collections.abc import Mapping
from contextlib import closing
from dataclasses import replace as dataclass_replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import branespace.app.runtime.agent_worker.session as worker_module
import tests.support.agents.sequential.runtime as runtime_fixtures
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    LocalSequentialComputerOperationApprovalPresenter,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.callback import (
    SequentialComputerDeferredResult,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.facts import (
    SequentialComputerMoveFacts,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.inspection import (
    SequentialRunComputerOperationInspector,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspector,
)
from branespace.app.services.computer_executions.custody.primitives import (
    PhysicalResourceGateAcquireState,
    PhysicalResourceGateOperationHandoff,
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
    connect_readonly_database,
    database_path,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from tests.support.agents.sequential.runtime import sequential_runtime_fixture
from tests.support.agents.storage_inspection.computer import (
    SQLiteSequentialRunComputerOperationInspectionSnapshotReader,
)
from tests.support.agents.storage_inspection.runs import (
    SQLiteSequentialInspectionSnapshotReader,
)

_PRIVATE_ARGUMENT = "computer-private-argument-f8206a11"


class SequentialAgentComputerCallbackSystemTests(unittest.TestCase):
    def test_per_operation_approval_parks_before_t1_then_consumes_with_execution(
        self,
    ) -> None:
        private_argument = "per-operation-private-6aa5a1c0"
        source = (
            "def handle(request, context):\n"
            "    observed = context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            f"'arguments': ['%s', {private_argument!r}], 'cwd': '/tmp'}})\n"
            "    if observed['response']['outcome'] != 'launch_failed':\n"
            "        raise AssertionError('computer response changed')\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'per-operation-known'}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                computer_approval_requirement="per_operation",
            ) as arranged,
        ):
            observed_packets = []

            def approve_at_controlling_terminal(_presenter, packet) -> bool:
                observed_packets.append(packet)
                with closing(
                    connect_existing_database(database_path(arranged.app_home))
                ) as connection:
                    approval = connection.execute(
                        """
                        SELECT state, callback_ordinal,
                               prospective_allowance_ordinal
                        FROM agent_run_sequential_computer_operation_approvals
                        WHERE run_id = ?
                        """,
                        (packet.plan.payload["run_id"],),
                    ).fetchone()
                    move_count = connection.execute(
                        "SELECT COUNT(*) FROM moves WHERE run_id = ?",
                        (packet.plan.payload["run_id"],),
                    ).fetchone()[0]
                    operation_count = connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM agent_run_sequential_computer_operations
                        WHERE run_id = ?
                        """,
                        (packet.plan.payload["run_id"],),
                    ).fetchone()[0]
                    delegation = connection.execute(
                        """
                        SELECT allowance_reserved, active_operation_id
                        FROM agent_run_sequential_delegations
                        WHERE run_id = ?
                        """,
                        (packet.plan.payload["run_id"],),
                    ).fetchone()
                self.assertEqual(tuple(approval), ("prepared", 1, 1))
                self.assertEqual((move_count, operation_count), (0, 0))
                self.assertEqual(tuple(delegation), (0, None))
                handoff = PhysicalResourceGateOperationHandoff()
                acquired = arranged.computer_process_gates.try_acquire_physical_resource(
                    physical_resource_lock_id=(
                        arranged.computer_resource.physical_resource_lock_id
                    ),
                    operation_id=str(uuid4()),
                    handoff=handoff,
                )
                self.assertIs(acquired.state, PhysicalResourceGateAcquireState.ACQUIRED)
                handoff.claim()
                handoff.close_proven_pre_t1()
                return True

            with patch.object(
                LocalSequentialComputerOperationApprovalPresenter,
                "present",
                new=approve_at_controlling_terminal,
            ):
                result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(result.state, "succeeded", repr(result))
            self.assertEqual(
                result.response["output"],
                [{"type": "text", "text": "per-operation-known"}],
            )
            self.assertEqual(len(observed_packets), 1)
            packet = observed_packets[0]
            self.assertEqual(
                (
                    packet.plan.payload["callback_ordinal"],
                    packet.plan.payload["predicate_ordinal"],
                    packet.plan.payload["approval_requirement"],
                ),
                (1, 1, "per_operation"),
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                approval = connection.execute(
                    """
                    SELECT state, approved_at, consumed_at,
                           operation_id, prospective_allowance_ordinal
                    FROM agent_run_sequential_computer_operation_approvals
                    WHERE run_id = ?
                    """,
                    (result.run_id,),
                ).fetchone()
                operation = connection.execute(
                    """
                    SELECT state, operation_id, allowance_ordinal
                    FROM agent_run_sequential_computer_operations
                    WHERE run_id = ?
                    """,
                    (result.run_id,),
                ).fetchone()
                database_dump = "\n".join(connection.iterdump())
            self.assertEqual(approval[0], "consumed")
            self.assertIsNotNone(approval[1])
            self.assertIsNotNone(approval[2])
            self.assertEqual(approval[3], operation[1])
            self.assertEqual((approval[4], operation[2]), (1, 1))
            self.assertEqual(operation[0], "terminal_recorded")
            self.assertNotIn(private_argument, database_dump)

    def test_per_operation_approved_then_busy_gate_invalidates_without_t1(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'must-not-dispatch'], 'cwd': '/tmp'})\n"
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
            retained_handoffs = []

            def approve_while_resource_becomes_busy(_presenter, _packet) -> bool:
                handoff = PhysicalResourceGateOperationHandoff()
                acquired = arranged.computer_process_gates.try_acquire_physical_resource(
                    physical_resource_lock_id=(
                        arranged.computer_resource.physical_resource_lock_id
                    ),
                    operation_id=str(uuid4()),
                    handoff=handoff,
                )
                self.assertIs(acquired.state, PhysicalResourceGateAcquireState.ACQUIRED)
                handoff.claim()
                retained_handoffs.append(handoff)
                return True

            try:
                with patch.object(
                    LocalSequentialComputerOperationApprovalPresenter,
                    "present",
                    new=approve_while_resource_becomes_busy,
                ):
                    result = SequentialAgentRunCoordinator().execute(arranged.custody)
            finally:
                for handoff in retained_handoffs:
                    handoff.close_proven_pre_t1()

            self.assertEqual(
                (result.state, result.reason_code),
                ("failed", "computer_resource_unavailable"),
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
            self.assertEqual(tuple(approval), ("invalidated", "worker_unavailable"))
            self.assertEqual((move_count, operation_count), (0, 0))

    def test_per_operation_expiry_invalidates_approval_before_delegation_cas(
        self,
    ) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'must-not-dispatch'], 'cwd': '/tmp'})\n"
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
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                delegation_row = connection.execute(
                    """
                    SELECT state_changed_at,
                           json_extract(delegation_scope_json, '$.expires_at')
                    FROM agent_run_sequential_delegations
                    """
                ).fetchone()
            before_expiry, expires_at = tuple(delegation_row)
            approval_completed = False
            expiry_cas_observations: list[tuple[str, str, str, int]] = []
            exact_compare_and_set = SQLiteSequentialRunDelegationStore.compare_and_set

            def callback_clock() -> str:
                return expires_at if approval_completed else before_expiry

            def approve_then_expire(_presenter, _packet) -> bool:
                nonlocal approval_completed
                approval_completed = True
                return True

            def observe_expiry_cas(store, **kwargs):
                replacement = kwargs["replacement"]
                if replacement.state is SequentialRunDelegationState.EXPIRED:
                    approval = store._connection.execute(
                        """
                        SELECT state, invalidation_code
                        FROM agent_run_sequential_computer_operation_approvals
                        """
                    ).fetchone()
                    delegation = store._connection.execute(
                        """
                        SELECT state, revision
                        FROM agent_run_sequential_delegations
                        """
                    ).fetchone()
                    expiry_cas_observations.append((*tuple(approval), *tuple(delegation)))
                return exact_compare_and_set(store, **kwargs)

            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.callbacks.computer.execution.callback._utc_timestamp",
                    new=callback_clock,
                ),
                patch(
                    "branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator._now",
                    new=lambda: expires_at,
                ),
                patch.object(
                    LocalSequentialComputerOperationApprovalPresenter,
                    "present",
                    new=approve_then_expire,
                ),
                patch.object(
                    SQLiteSequentialRunDelegationStore,
                    "compare_and_set",
                    new=observe_expiry_cas,
                ),
            ):
                result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(
                expiry_cas_observations,
                [("invalidated", "delegation_changed", "active", 1)],
            )
            self.assertEqual(
                (result.state, result.reason_code),
                ("failed", "computer_delegation_expired"),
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
            self.assertEqual(tuple(approval), ("invalidated", "delegation_changed"))
            self.assertEqual((move_count, operation_count), (0, 0))

    def test_run_delegated_known_response_commits_t1_t2_and_delivers_once(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    observed = context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            f"'arguments': ['%s', {_PRIVATE_ARGUMENT!r}], 'cwd': '/tmp'}})\n"
            "    response = observed['response']\n"
            "    if (response['outcome'], response.get('termination'), "
            "response.get('stdout'), response.get('stderr')) != "
            "('launch_failed', None, None, None):\n"
            "        raise AssertionError('computer response changed')\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'computer-known'}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(result.state, "succeeded", repr(result))
            self.assertEqual(result.response["move_count"], 1)
            self.assertEqual(
                result.response["output"],
                [{"type": "text", "text": "computer-known"}],
            )
            self.assertFalse(
                arranged.computer_process_gates.is_physical_resource_quarantined(
                    physical_resource_lock_id=(arranged.computer_resource.physical_resource_lock_id)
                )
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                move_rows = connection.execute(
                    "SELECT move_type, state FROM moves WHERE run_id = ? ORDER BY sequence",
                    (result.run_id,),
                ).fetchall()
                operation_rows = connection.execute(
                    """
                    SELECT state, provider_outcome, allowance_ordinal,
                           terminal_event_id, operation_id
                    FROM agent_run_sequential_computer_operations
                    WHERE run_id = ?
                    """,
                    (result.run_id,),
                ).fetchall()
                event_types = tuple(
                    row[0]
                    for row in connection.execute(
                        "SELECT event_type FROM events ORDER BY rowid"
                    ).fetchall()
                )
                relation_count = connection.execute(
                    "SELECT COUNT(*) FROM relations WHERE relation_type = ?",
                    (SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,),
                ).fetchone()[0]
                database_dump = "\n".join(connection.iterdump())

            self.assertEqual(
                [tuple(row) for row in move_rows],
                [("agent.run.computer_execution.v1", MoveState.COMPLETED.value)],
            )
            self.assertEqual(
                [tuple(row) for row in operation_rows],
                [
                    (
                        "terminal_recorded",
                        "launch_failed",
                        1,
                        operation_rows[0][3],
                        operation_rows[0][4],
                    )
                ],
            )
            self.assertIsNotNone(operation_rows[0][3])
            self.assertEqual(
                event_types.count(SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE),
                1,
            )
            self.assertEqual(
                event_types.count(SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE),
                1,
            )
            self.assertEqual(relation_count, 1)
            self.assertNotIn(_PRIVATE_ARGUMENT, database_dump)
            inspection = SequentialRunComputerOperationInspector(
                SQLiteSequentialRunComputerOperationInspectionSnapshotReader(
                    app_home=arranged.app_home
                )
            ).inspect(operation_id=operation_rows[0][4])
            self.assertEqual(
                (inspection.validation_state, inspection.reason_code),
                ("valid", None),
            )
            self.assertIsNotNone(inspection.record)
            assert inspection.record is not None
            self.assertFalse(inspection.record["resource_quarantined"])
            self.assertNotIn(_PRIVATE_ARGUMENT, repr(inspection.to_payload()))

            unrelated_operation_id = str(uuid4())
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO computer_execution_physical_resource_reservations (
                        physical_resource_lock_id,
                        operation_schema_id,
                        operation_id,
                        reserved_at
                    ) VALUES (?, 'computer.execute.operation_record.v1', ?, ?)
                    """,
                    (
                        arranged.computer_resource.physical_resource_lock_id,
                        unrelated_operation_id,
                        "2026-08-01T12:30:00Z",
                    ),
                )

            later_reservation = SequentialAgentRunInspector(
                SQLiteSequentialInspectionSnapshotReader(app_home=arranged.app_home)
            ).inspect(job_id=result.job_id)
            self.assertEqual(
                (later_reservation.classification, later_reservation.reason_code),
                ("completed", None),
            )
            self.assertIsNotNone(later_reservation.record)
            assert later_reservation.record is not None
            self.assertTrue(later_reservation.record["resource_quarantined"])

    def test_t1_reservation_readback_mismatch_never_invokes_provider(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'must-not-dispatch'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            exact_read = SQLiteSequentialRunComputerExecutionStore.get_physical_resource_reservation
            present_read_count = 0

            def corrupt_intent_receipt(store, lock_id):
                nonlocal present_read_count
                reservation = exact_read(store, lock_id)
                if reservation is None:
                    return None
                present_read_count += 1
                if present_read_count == 1:
                    return reservation
                return dataclass_replace(
                    reservation,
                    reserved_at="2026-08-01T12:00:59Z",
                )

            with (
                patch.object(
                    SQLiteSequentialRunComputerExecutionStore,
                    "get_physical_resource_reservation",
                    new=corrupt_intent_receipt,
                ),
                patch.object(
                    ComputerResourceOperationHandoff,
                    "invoke",
                    autospec=True,
                ) as provider_invoke,
            ):
                result = SequentialAgentRunCoordinator().execute(arranged.custody)

            # The second present reservation is validated inside the intent writer.
            self.assertEqual(
                (result.state, result.reason_code),
                ("failed", "binding_or_authority_changed"),
            )
            self.assertGreaterEqual(present_read_count, 2)
            provider_invoke.assert_not_called()
            self._assert_computer_readback(
                arranged, result.run_id, operation=None, move=None, reservations=0, terminals=0
            )

        exact_read_delivery = SequentialComputerDeferredResult._read_delivery
        for store_name, read_method in (
            ("operations", "get_operation"),
            ("delegations", "get"),
        ):
            with (
                self.subTest(readback_drift=store_name),
                tempfile.TemporaryDirectory() as temporary,
                sequential_runtime_fixture(
                    Path(temporary),
                    handler_source=source,
                ) as arranged,
            ):
                sent_operations: list[str] = []
                drift_reads = []
                original_send = worker_module._send_operation_result

                def read_with_drift(
                    custody: SequentialComputerDeferredResult,
                    persistence,
                    *,
                    _reads=drift_reads,
                    _store_name: str = store_name,
                    _read_method: str = read_method,
                ) -> Mapping[str, object]:
                    store = getattr(persistence, _store_name)
                    with patch.object(type(store), _read_method, return_value=None) as missing:
                        _reads.append(missing)
                        return exact_read_delivery(custody, persistence)

                def record_send(
                    *args: object,
                    _sent_operations: list[str] = sent_operations,
                    _original_send: object = original_send,
                    **kwargs: object,
                ) -> None:
                    _sent_operations.append(args[3].operation)  # type: ignore[attr-defined]
                    _original_send(*args, **kwargs)  # type: ignore[operator]

                with (
                    patch.object(
                        SequentialComputerDeferredResult,
                        "_read_delivery",
                        new=read_with_drift,
                    ),
                    patch.object(worker_module, "_send_operation_result", new=record_send),
                ):
                    drifted = SequentialAgentRunCoordinator().execute(arranged.custody)

                self.assertEqual(
                    (drifted.state, drifted.reason_code, drifted.response),
                    ("outcome_unknown", "role_effect_outcome_unknown", None),
                )
                self.assertEqual([read.call_count for read in drift_reads], [1])
                self.assertEqual(sent_operations, [])
                with closing(
                    connect_existing_database(database_path(arranged.app_home))
                ) as connection:
                    run_state = connection.execute(
                        "SELECT state FROM runs WHERE id = ?",
                        (drifted.run_id,),
                    ).fetchone()[0]
                    moves = connection.execute(
                        "SELECT state FROM moves WHERE run_id = ? ORDER BY sequence",
                        (drifted.run_id,),
                    ).fetchall()
                    operations = connection.execute(
                        """
                        SELECT state, allowance_ordinal
                        FROM agent_run_sequential_computer_operations
                        WHERE run_id = ?
                        """,
                        (drifted.run_id,),
                    ).fetchall()
                    delegation = connection.execute(
                        """
                        SELECT state, allowance_reserved, next_allowance_ordinal,
                               active_operation_id
                        FROM agent_run_sequential_delegations
                        WHERE run_id = ?
                        """,
                        (drifted.run_id,),
                    ).fetchone()
                self.assertEqual(run_state, "running")
                self.assertEqual([tuple(row) for row in moves], [("completed",)])
                self.assertEqual(
                    [tuple(row) for row in operations],
                    [("terminal_recorded", 1)],
                )
                self.assertEqual(tuple(delegation), ("exhausted", 1, 2, None))

    def test_t2_readback_is_owner_sensitive_after_release_reacquisition(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'owner-sensitive-t2'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'owner-sensitive-known'}]}\n"
        )
        exact_readback = SequentialComputerMoveFacts.require_computer_execution_terminal_readback

        for observed_owner in ("foreign", "old"):
            with (
                self.subTest(observed_owner=observed_owner),
                tempfile.TemporaryDirectory() as temporary,
                sequential_runtime_fixture(
                    Path(temporary),
                    handler_source=source,
                ) as arranged,
            ):
                readback_count = 0

                def readback_with_reacquisition(
                    facts,
                    *,
                    _observed_owner=observed_owner,
                    **kwargs,
                ):
                    nonlocal readback_count
                    readback_count += 1
                    reservation = facts._captured_reservation
                    self.assertIsNotNone(reservation)
                    assert reservation is not None
                    observed = (
                        dataclass_replace(
                            reservation,
                            operation_id="00000000-0000-4000-8000-000000000099",
                            reserved_at="2026-08-01T12:30:00Z",
                        )
                        if _observed_owner == "foreign"
                        else reservation
                    )

                    def read_observed_owner(_store, lock_id):
                        self.assertEqual(lock_id, reservation.physical_resource_lock_id)
                        return observed

                    with patch.object(
                        SQLiteSequentialRunComputerExecutionStore,
                        "get_physical_resource_reservation",
                        new=read_observed_owner,
                    ):
                        return exact_readback(facts, **kwargs)

                with patch.object(
                    SequentialComputerMoveFacts,
                    "require_computer_execution_terminal_readback",
                    new=readback_with_reacquisition,
                ):
                    result = SequentialAgentRunCoordinator().execute(arranged.custody)

                self.assertEqual(readback_count, 1)
                if observed_owner == "foreign":
                    self.assertEqual(result.state, "succeeded")
                    self._assert_computer_readback(
                        arranged,
                        result.run_id,
                        operation=("terminal_recorded", "launch_failed"),
                        move="completed",
                        reservations=0,
                        terminals=1,
                    )
                else:
                    self.assertEqual(
                        (result.state, result.reason_code),
                        ("outcome_unknown", "role_effect_outcome_unknown"),
                    )
                    # The effect ran but the old owner invalidates the terminal writer.
                    self._assert_computer_readback(
                        arranged,
                        result.run_id,
                        operation=("intent_recorded", None),
                        move="running",
                        reservations=1,
                        terminals=0,
                    )

    def test_lost_computer_commit_acknowledgements_withhold_delivery(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'acknowledgement'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        for receipt in ("acknowledge_intent_commit", "acknowledge_terminal_commit"):
            with (
                self.subTest(receipt=receipt),
                tempfile.TemporaryDirectory() as temporary,
                sequential_runtime_fixture(Path(temporary), handler_source=source) as arranged,
                patch.object(
                    SequentialComputerMoveFacts,
                    receipt,
                    autospec=True,
                    side_effect=RuntimeError("lost commit acknowledgement"),
                ) as acknowledge,
                patch.object(
                    ComputerResourceOperationHandoff,
                    "invoke",
                    autospec=True,
                    side_effect=ComputerResourceOperationHandoff.invoke,
                ) as provider_invoke,
                patch.object(
                    worker_module,
                    "_send_operation_result",
                    wraps=worker_module._send_operation_result,
                ) as send,
            ):
                result = SequentialAgentRunCoordinator().execute(arranged.custody)
                acknowledge.assert_called_once()
                self.assertEqual(
                    (result.state, result.reason_code, result.response),
                    ("outcome_unknown", "role_effect_outcome_unknown", None),
                )
                send.assert_called_once()
                frame = send.call_args.args[3]
                self.assertEqual((frame.operation, frame.state), ("computer_execution", "failed"))
                if receipt == "acknowledge_intent_commit":
                    provider_invoke.assert_not_called()
                    self._assert_computer_readback(
                        arranged,
                        result.run_id,
                        operation=("intent_recorded", None),
                        move="running",
                        reservations=1,
                        terminals=0,
                    )
                else:
                    provider_invoke.assert_called_once()
                    self._assert_computer_readback(
                        arranged,
                        result.run_id,
                        operation=("terminal_recorded", "launch_failed"),
                        move="completed",
                        reservations=0,
                        terminals=1,
                    )

    def _assert_computer_readback(
        self, arranged, run_id, *, operation, move, reservations, terminals
    ):
        with closing(connect_readonly_database(database_path(arranged.app_home))) as connection:
            operations = connection.execute(
                "SELECT state, provider_outcome FROM agent_run_sequential_computer_operations WHERE run_id = ?",
                (run_id,),
            ).fetchall()
            moves = connection.execute(
                "SELECT state FROM moves WHERE run_id = ?", (run_id,)
            ).fetchall()
            reservation_count = connection.execute(
                "SELECT COUNT(*) FROM computer_execution_physical_resource_reservations"
            ).fetchone()[0]
            terminal_count = connection.execute(
                "SELECT COUNT(*) FROM events WHERE event_type = ?",
                (SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,),
            ).fetchone()[0]
        self.assertEqual(
            [tuple(row) for row in operations], [] if operation is None else [operation]
        )
        self.assertEqual([row[0] for row in moves], [] if move is None else [move])
        self.assertEqual(reservation_count, reservations)
        self.assertEqual(terminal_count, terminals)

    def test_unapproved_executable_fails_before_move_or_operation_t1(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/echo', "
            "'arguments': ['must-not-run'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(
                (result.state, result.reason_code),
                ("failed", "computer_admission_invalid"),
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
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
            self.assertEqual((move_count, operation_count), (0, 0))
            self.assertFalse(
                arranged.computer_process_gates.is_physical_resource_quarantined(
                    physical_resource_lock_id=(arranged.computer_resource.physical_resource_lock_id)
                )
            )

    def test_exhausted_second_callback_adds_no_second_move_or_operation(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    payload = {'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'once'], 'cwd': '/tmp'}\n"
            "    context.execute_bound_computer(request=payload)\n"
            "    context.execute_bound_computer(request=payload)\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(
                (result.state, result.reason_code),
                ("failed", "computer_delegation_exhausted"),
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                moves = connection.execute(
                    "SELECT state FROM moves WHERE run_id = ? ORDER BY sequence",
                    (result.run_id,),
                ).fetchall()
                operations = connection.execute(
                    """
                    SELECT state, allowance_ordinal
                    FROM agent_run_sequential_computer_operations
                    WHERE run_id = ?
                    """,
                    (result.run_id,),
                ).fetchall()
            self.assertEqual(
                [tuple(row) for row in moves],
                [(MoveState.COMPLETED.value,)],
            )
            self.assertEqual(
                [tuple(row) for row in operations],
                [("terminal_recorded", 1)],
            )

    def test_provider_uncertainty_keeps_intent_and_quarantines_without_t2(self) -> None:
        exact_writer = runtime_fixtures._write_computer_plugin
        private_failure = "private-computer-provider-failure-9b45c29e"

        def write_failing_computer(
            source_root: Path,
            *,
            response_payload: Mapping[str, object],
        ) -> None:
            exact_writer(source_root, response_payload=response_payload)
            runtime_path = source_root / "sequential_computer" / "runtime.py"
            source = runtime_path.read_text(encoding="utf-8")
            start = "def execute(request, context):\n"
            end = "\n\ndef register(context):\n"
            if source.count(start) != 1 or source.count(end) != 1:
                raise AssertionError("sequential computer fixture handler changed")
            prefix, remainder = source.split(start, 1)
            _handler, suffix = remainder.split(end, 1)
            runtime_path.write_text(
                prefix + start + f"    raise RuntimeError({private_failure!r})\n" + end + suffix,
                encoding="utf-8",
            )

        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'uncertain'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with (
            patch.object(
                runtime_fixtures,
                "_write_computer_plugin",
                write_failing_computer,
            ),
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(
                (result.state, result.reason_code),
                ("outcome_unknown", "role_effect_outcome_unknown"),
            )
            lock_id = arranged.computer_resource.physical_resource_lock_id
            self.assertTrue(
                arranged.computer_process_gates.is_physical_resource_quarantined(
                    physical_resource_lock_id=lock_id
                )
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                moves = connection.execute(
                    "SELECT state FROM moves WHERE run_id = ? ORDER BY sequence",
                    (result.run_id,),
                ).fetchall()
                operations = connection.execute(
                    """
                    SELECT state, provider_outcome
                    FROM agent_run_sequential_computer_operations
                    WHERE run_id = ?
                    """,
                    (result.run_id,),
                ).fetchall()
                delegation = connection.execute(
                    """
                    SELECT state, allowance_reserved, active_operation_id
                    FROM agent_run_sequential_delegations
                    WHERE run_id = ?
                    """,
                    (result.run_id,),
                ).fetchone()
                terminal_count = connection.execute(
                    "SELECT COUNT(*) FROM events WHERE event_type = ?",
                    (SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,),
                ).fetchone()[0]
                relation_count = connection.execute(
                    "SELECT COUNT(*) FROM relations WHERE relation_type = ?",
                    (SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,),
                ).fetchone()[0]
                database_dump = "\n".join(connection.iterdump())
            self.assertEqual([tuple(row) for row in moves], [(MoveState.RUNNING.value,)])
            self.assertEqual(
                [tuple(row) for row in operations],
                [("intent_recorded", None)],
            )
            self.assertEqual(tuple(delegation)[:2], ("quarantined", 1))
            self.assertIsNotNone(delegation[2])
            self.assertEqual((terminal_count, relation_count), (0, 0))
            self.assertNotIn(private_failure, database_dump)

    def test_busy_physical_gate_fails_before_move_or_operation_t1(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'must-not-dispatch'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            ready = threading.Event()
            release = threading.Event()
            errors: list[BaseException] = []
            lock_id = arranged.computer_resource.physical_resource_lock_id

            def hold_physical_gate() -> None:
                handoff = PhysicalResourceGateOperationHandoff()
                try:
                    acquired = arranged.computer_process_gates.try_acquire_physical_resource(
                        physical_resource_lock_id=lock_id,
                        operation_id=str(uuid4()),
                        handoff=handoff,
                    )
                    if acquired.state is not PhysicalResourceGateAcquireState.ACQUIRED:
                        raise AssertionError("fixture physical gate was not acquired")
                    handoff.claim()
                    ready.set()
                    if not release.wait(10.0):
                        raise AssertionError("fixture physical gate release timed out")
                    handoff.close_proven_pre_t1()
                except BaseException as exc:
                    errors.append(exc)
                    ready.set()

            holder = threading.Thread(target=hold_physical_gate)
            holder.start()
            self.assertTrue(ready.wait(10.0))
            try:
                if errors:
                    raise errors[0]
                result = SequentialAgentRunCoordinator().execute(arranged.custody)
            finally:
                release.set()
                holder.join(10.0)

            self.assertFalse(holder.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(
                (result.state, result.reason_code),
                ("failed", "computer_resource_unavailable"),
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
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
            self.assertEqual((move_count, operation_count), (0, 0))
            self.assertFalse(
                arranged.computer_process_gates.is_physical_resource_quarantined(
                    physical_resource_lock_id=lock_id
                )
            )
