"""Native computer operation projections and exact shared physical reservations."""

from contextlib import contextmanager

from psycopg import Error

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
from branespace.data_layer.postgresql.computer.records import (
    _RUN_OPERATION_COLUMNS,
    _RUN_OPERATION_COLUMNS_SQL,
)
from branespace.data_layer.postgresql.computer.terminal_reads import (
    PostgreSQLSequentialComputerOperationReader,
)
from branespace.kernel.ports.agents.sequential_computer_executions import (
    SequentialRunComputerExecutionCompareAndSetError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_TABLE = "agent_run_sequential_computer_operations"
_LOCKS = "computer_execution_physical_resource_reservations"
_LOCK_COLUMNS = "physical_resource_lock_id, operation_schema_id, operation_id, reserved_at"
_EXPECTED_WHERE = " AND ".join(
    "operation_id=%s" if key == "operation_id" else f"{key} IS NOT DISTINCT FROM %s"
    for key in _RUN_OPERATION_COLUMNS
)


class PostgreSQLSequentialComputerOperationStore(PostgreSQLSequentialComputerOperationReader):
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
        self._delegations, self._runtime, self._events = delegations, runtime, events
        self._history, self._expected_history = history, expected_history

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
                row = self._connection.execute(
                    f"INSERT INTO {_TABLE} ({_RUN_OPERATION_COLUMNS_SQL}) "
                    f"VALUES ({', '.join('%s' for _ in _RUN_OPERATION_COLUMNS)}) "
                    f"RETURNING {_RUN_OPERATION_COLUMNS_SQL}",
                    _values(exact),
                ).fetchone()
                lock = self._connection.execute(
                    f"INSERT INTO {_LOCKS} ({_LOCK_COLUMNS}) VALUES (%s, %s, %s, %s) RETURNING {_LOCK_COLUMNS}",
                    _lock_values(reservation),
                ).fetchone()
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
                row = self._connection.execute(
                    f"UPDATE {_TABLE} SET state=%s, terminal_event_id=%s, provider_outcome=%s, updated_at=%s "
                    f"WHERE {_EXPECTED_WHERE} RETURNING {_RUN_OPERATION_COLUMNS_SQL}",
                    (
                        after.state.value,
                        event.id,
                        after.provider_outcome,
                        after.payload["updated_at"],
                        *_values(before),
                    ),
                ).fetchone()
                if row is None:
                    raise SequentialRunComputerExecutionCompareAndSetError(
                        "Computer operation compare-and-set lost."
                    )
                lock = self._connection.execute(
                    f"DELETE FROM {_LOCKS} WHERE physical_resource_lock_id=%s AND operation_schema_id=%s "
                    f"AND operation_id=%s AND reserved_at=%s RETURNING {_LOCK_COLUMNS}",
                    _lock_values(reservation),
                ).fetchone()
        except Error:
            unavailable()
        return verify_terminalized_operation_readback(
            self, after=after, reservation=reservation, row=row, lock=lock
        )

    _readback = operation_rules._readback


_values = operation_values
_lock_values = lock_values
