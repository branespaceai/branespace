"""Native computer operation projections and exact shared physical reservations."""

from contextlib import contextmanager

from pyodbc import Error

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
from branespace.data_layer.sqlserver.computer.terminal_reads import (
    SQLServerSequentialComputerOperationReader,
)
from branespace.data_layer.sqlserver.database.mutations import mutate_returning
from branespace.kernel.ports.agents.sequential_computer_executions import (
    SequentialRunComputerExecutionCompareAndSetError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_TABLE = "agent_run_sequential_computer_operations"
_LOCKS = "computer_execution_physical_resource_reservations"
_LOCK_COLUMNS = "physical_resource_lock_id, operation_schema_id, operation_id, reserved_at"


class SQLServerSequentialComputerOperationStore(SQLServerSequentialComputerOperationReader):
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
                    (
                        "INSERT INTO agent_run_sequential_computer_operations (schema_id, "
                        "schema_version, operation_id, invocation_id, job_id, run_id, move_id, "
                        "move_sequence, delegation_id, delegation_scope_digest, allowance_ordinal, "
                        "physical_resource_lock_id, binding_digest, policy_digest, limits_digest, "
                        "plan_commitment, operation_request_commitment, state, intent_event_id, "
                        "terminal_event_id, provider_outcome, created_at, updated_at) VALUES "
                        "(%(1)s, %(2)s, %(3)s, %(4)s, %(5)s, %(6)s, %(7)s, %(8)s, %(9)s, %(10)s, "
                        "%(11)s, %(12)s, %(13)s, %(14)s, %(15)s, %(16)s, %(17)s, %(18)s, %(19)s, "
                        "%(20)s, %(21)s, %(22)s, %(23)s)"
                    ),
                    _values(exact),
                    select=(
                        "SELECT schema_id, schema_version, operation_id, invocation_id, "
                        "job_id, run_id, move_id, move_sequence, delegation_id, "
                        "delegation_scope_digest, allowance_ordinal, "
                        "physical_resource_lock_id, binding_digest, policy_digest, "
                        "limits_digest, plan_commitment, operation_request_commitment, state, "
                        "intent_event_id, terminal_event_id, provider_outcome, created_at, "
                        "updated_at FROM agent_run_sequential_computer_operations WHERE "
                        "operation_id=%(3)s"
                    ),
                    select_bindings=("3",),
                    deleting=False,
                )
                lock = mutate_returning(
                    self._connection,
                    self._transactions,
                    (
                        "INSERT INTO computer_execution_physical_resource_reservations "
                        "(physical_resource_lock_id, operation_schema_id, operation_id, "
                        "reserved_at) VALUES (%(1)s, %(2)s, %(3)s, %(4)s)"
                    ),
                    _lock_values(reservation),
                    select=(
                        "SELECT physical_resource_lock_id, operation_schema_id, operation_id, "
                        "reserved_at FROM computer_execution_physical_resource_reservations "
                        "WHERE physical_resource_lock_id=%(1)s"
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
                    (
                        "UPDATE agent_run_sequential_computer_operations SET state=%(1)s, "
                        "terminal_event_id=%(2)s, provider_outcome=%(3)s, updated_at=%(4)s WHERE "
                        "(schema_id=%(5)s OR (schema_id IS NULL AND %(5)s IS NULL)) AND "
                        "(schema_version=%(6)s OR (schema_version IS NULL AND %(6)s IS NULL)) AND "
                        "operation_id=%(7)s AND (invocation_id=%(8)s OR (invocation_id IS NULL AND "
                        "%(8)s IS NULL)) AND (job_id=%(9)s OR (job_id IS NULL AND %(9)s IS NULL)) "
                        "AND (run_id=%(10)s OR (run_id IS NULL AND %(10)s IS NULL)) AND "
                        "(move_id=%(11)s OR (move_id IS NULL AND %(11)s IS NULL)) AND "
                        "(move_sequence=%(12)s OR (move_sequence IS NULL AND %(12)s IS NULL)) AND "
                        "(delegation_id=%(13)s OR (delegation_id IS NULL AND %(13)s IS NULL)) AND "
                        "(delegation_scope_digest=%(14)s OR (delegation_scope_digest IS NULL AND "
                        "%(14)s IS NULL)) AND (allowance_ordinal=%(15)s OR (allowance_ordinal IS "
                        "NULL AND %(15)s IS NULL)) AND (physical_resource_lock_id=%(16)s OR "
                        "(physical_resource_lock_id IS NULL AND %(16)s IS NULL)) AND "
                        "(binding_digest=%(17)s OR (binding_digest IS NULL AND %(17)s IS NULL)) "
                        "AND (policy_digest=%(18)s OR (policy_digest IS NULL AND %(18)s IS NULL)) "
                        "AND (limits_digest=%(19)s OR (limits_digest IS NULL AND %(19)s IS NULL)) "
                        "AND (plan_commitment=%(20)s OR (plan_commitment IS NULL AND %(20)s IS "
                        "NULL)) AND (operation_request_commitment=%(21)s OR "
                        "(operation_request_commitment IS NULL AND %(21)s IS NULL)) AND "
                        "(state=%(22)s OR (state IS NULL AND %(22)s IS NULL)) AND "
                        "(intent_event_id=%(23)s OR (intent_event_id IS NULL AND %(23)s IS NULL)) "
                        "AND (terminal_event_id=%(24)s OR (terminal_event_id IS NULL AND %(24)s IS "
                        "NULL)) AND (provider_outcome=%(25)s OR (provider_outcome IS NULL AND "
                        "%(25)s IS NULL)) AND (created_at=%(26)s OR (created_at IS NULL AND %(26)s "
                        "IS NULL)) AND (updated_at=%(27)s OR (updated_at IS NULL AND %(27)s IS "
                        "NULL))"
                    ),
                    (
                        after.state.value,
                        event.id,
                        after.provider_outcome,
                        after.payload["updated_at"],
                        *_values(before),
                    ),
                    select=(
                        "SELECT schema_id, schema_version, operation_id, invocation_id, "
                        "job_id, run_id, move_id, move_sequence, delegation_id, "
                        "delegation_scope_digest, allowance_ordinal, "
                        "physical_resource_lock_id, binding_digest, policy_digest, "
                        "limits_digest, plan_commitment, operation_request_commitment, state, "
                        "intent_event_id, terminal_event_id, provider_outcome, created_at, "
                        "updated_at FROM agent_run_sequential_computer_operations WHERE "
                        "operation_id=%(7)s"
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
                    (
                        "DELETE FROM computer_execution_physical_resource_reservations WHERE "
                        "physical_resource_lock_id=%(1)s AND operation_schema_id=%(2)s AND "
                        "operation_id=%(3)s AND reserved_at=%(4)s"
                    ),
                    _lock_values(reservation),
                    select=(
                        "SELECT physical_resource_lock_id, operation_schema_id, operation_id, "
                        "reserved_at FROM computer_execution_physical_resource_reservations "
                        "WHERE physical_resource_lock_id=%(1)s"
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
