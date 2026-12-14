"""Native computer operation projections and exact shared physical reservations."""

from contextlib import contextmanager

from oracledb import Error

from branespace.data_layer.common.agent_custody.computer import operation_rules
from branespace.data_layer.common.agent_custody.computer.operation_rules import (
    lock_values,
    operation_values,
    prepare_intent_operation_create,
    prepare_operation_terminalize,
    unavailable,
    verify_created_operation_readback,
    verify_terminalized_operation_readback,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.oracle.computer.terminal_reads import (
    OracleSequentialComputerOperationReader,
)
from branespace.data_layer.oracle.database.mutations import mutate_returning
from branespace.kernel.ports.agents.sequential_computer_executions import (
    SequentialRunComputerExecutionCompareAndSetError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_TABLE = "agent_run_sequential_computer_operations"
_LOCKS = "computer_execution_physical_resource_reservations"
_LOCK_COLUMNS = "physical_resource_lock_id, operation_schema_id, operation_id, reserved_at"


class OracleSequentialComputerOperationStore(OracleSequentialComputerOperationReader):
    def __init__(
        self,
        connection,
        transactions,
        *,
        delegations,
        runtime,
        events,
        history,
        expected_history=None,
    ):
        super().__init__(connection, transactions)
        self._delegations, self._runtime, self._events = (delegations, runtime, events)
        self._history, self._expected_history = (history, expected_history)

    _participants = operation_rules._participants

    @contextmanager
    def _snapshot(self):
        try:
            self._participants()
            with super()._snapshot():
                self._history.require_current(self._expected_history)
                yield
        except TransactionScopeError:
            unavailable()

    _writer = operation_rules._writer
    _event = operation_rules._event
    _intent = operation_rules._intent

    def create_intent_operation(self, *, scope, operation):
        exact, reservation = prepare_intent_operation_create(self, scope=scope, operation=operation)
        try:
            with repository_write(self, scope):
                row = mutate_returning(
                    self._connection,
                    self._transactions,
                    "INSERT INTO agent_run_sequential_computer_operations (schema_id, schema_version, operation_id,"
                    " invocation_id, job_id, run_id, move_id, move_sequence, delegation_id, "
                    "delegation_scope_digest, allowance_ordinal, physical_resource_lock_id, binding_digest, "
                    "policy_digest, limits_digest, plan_commitment, operation_request_commitment, state, "
                    "intent_event_id, terminal_event_id, provider_outcome, created_at, updated_at) VALUES (:1, :2, "
                    ":3, :4, :5, :6, :7, :8, :9, :10, :11, :12, :13, :14, :15, :16, :17, :18, :19, :20, :21, :22, "
                    ":23)",
                    _values(exact),
                    select=(
                        "SELECT schema_id, schema_version, operation_id, invocation_id, job_id, run_id, "
                        "move_id, move_sequence, delegation_id, delegation_scope_digest, allowance_ordinal, "
                        "physical_resource_lock_id, binding_digest, policy_digest, limits_digest, "
                        "plan_commitment, operation_request_commitment, state, intent_event_id, "
                        "terminal_event_id, provider_outcome, created_at, updated_at FROM "
                        "agent_run_sequential_computer_operations WHERE operation_id=:3"
                    ),
                    select_bindings=("3",),
                    deleting=False,
                )
                lock = mutate_returning(
                    self._connection,
                    self._transactions,
                    "INSERT INTO computer_execution_physical_resource_reservations (physical_resource_lock_id, "
                    "operation_schema_id, operation_id, reserved_at) VALUES (:1, :2, :3, :4)",
                    _lock_values(reservation),
                    select=(
                        "SELECT physical_resource_lock_id, operation_schema_id, operation_id, reserved_at "
                        "FROM computer_execution_physical_resource_reservations WHERE "
                        "physical_resource_lock_id=:1"
                    ),
                    select_bindings=("1",),
                    deleting=False,
                )
        except Error:
            unavailable()
        return verify_created_operation_readback(
            self, exact=exact, reservation=reservation, row=row, lock=lock
        )

    def terminalize_operation(self, *, scope, expected, replacement):
        before, after, event, reservation = prepare_operation_terminalize(
            self, scope=scope, expected=expected, replacement=replacement
        )
        try:
            with repository_write(self, scope):
                row = mutate_returning(
                    self._connection,
                    self._transactions,
                    "UPDATE agent_run_sequential_computer_operations SET state=:1, terminal_event_id=:2, "
                    "provider_outcome=:3, updated_at=:4 WHERE (schema_id=:5 OR (schema_id IS NULL AND :5 IS NULL)) "
                    "AND (schema_version=:6 OR (schema_version IS NULL AND :6 IS NULL)) AND operation_id=:7 AND "
                    "(invocation_id=:8 OR (invocation_id IS NULL AND :8 IS NULL)) AND (job_id=:9 OR (job_id IS NULL"
                    " AND :9 IS NULL)) AND (run_id=:10 OR (run_id IS NULL AND :10 IS NULL)) AND (move_id=:11 OR "
                    "(move_id IS NULL AND :11 IS NULL)) AND (move_sequence=:12 OR (move_sequence IS NULL AND :12 IS"
                    " NULL)) AND (delegation_id=:13 OR (delegation_id IS NULL AND :13 IS NULL)) AND "
                    "(delegation_scope_digest=:14 OR (delegation_scope_digest IS NULL AND :14 IS NULL)) AND "
                    "(allowance_ordinal=:15 OR (allowance_ordinal IS NULL AND :15 IS NULL)) AND "
                    "(physical_resource_lock_id=:16 OR (physical_resource_lock_id IS NULL AND :16 IS NULL)) AND "
                    "(binding_digest=:17 OR (binding_digest IS NULL AND :17 IS NULL)) AND (policy_digest=:18 OR "
                    "(policy_digest IS NULL AND :18 IS NULL)) AND (limits_digest=:19 OR (limits_digest IS NULL AND "
                    ":19 IS NULL)) AND (plan_commitment=:20 OR (plan_commitment IS NULL AND :20 IS NULL)) AND "
                    "(operation_request_commitment=:21 OR (operation_request_commitment IS NULL AND :21 IS NULL)) "
                    "AND (state=:22 OR (state IS NULL AND :22 IS NULL)) AND (intent_event_id=:23 OR "
                    "(intent_event_id IS NULL AND :23 IS NULL)) AND (terminal_event_id=:24 OR (terminal_event_id IS"
                    " NULL AND :24 IS NULL)) AND (provider_outcome=:25 OR (provider_outcome IS NULL AND :25 IS "
                    "NULL)) AND (created_at=:26 OR (created_at IS NULL AND :26 IS NULL)) AND (updated_at=:27 OR "
                    "(updated_at IS NULL AND :27 IS NULL))",
                    (
                        after.state.value,
                        event.id,
                        after.provider_outcome,
                        after.payload["updated_at"],
                        *_values(before),
                    ),
                    select=(
                        "SELECT schema_id, schema_version, operation_id, invocation_id, job_id, run_id, "
                        "move_id, move_sequence, delegation_id, delegation_scope_digest, allowance_ordinal, "
                        "physical_resource_lock_id, binding_digest, policy_digest, limits_digest, "
                        "plan_commitment, operation_request_commitment, state, intent_event_id, "
                        "terminal_event_id, provider_outcome, created_at, updated_at FROM "
                        "agent_run_sequential_computer_operations WHERE operation_id=:7"
                    ),
                    select_bindings=("7",),
                    deleting=False,
                )
                if row is None:
                    raise SequentialRunComputerExecutionCompareAndSetError(
                        "Computer operation compare-and-set lost."
                    )
                lock = mutate_returning(
                    self._connection,
                    self._transactions,
                    "DELETE FROM computer_execution_physical_resource_reservations WHERE "
                    "physical_resource_lock_id=:1 AND operation_schema_id=:2 AND operation_id=:3 AND reserved_at=:4",
                    _lock_values(reservation),
                    select=(
                        "SELECT physical_resource_lock_id, operation_schema_id, operation_id, reserved_at "
                        "FROM computer_execution_physical_resource_reservations WHERE "
                        "physical_resource_lock_id=:1"
                    ),
                    select_bindings=("1",),
                    deleting=True,
                )
        except Error:
            unavailable()
        return verify_terminalized_operation_readback(
            self, after=after, reservation=reservation, row=row, lock=lock
        )

    _readback = operation_rules._readback


_values = operation_values
_lock_values = lock_values
