"""Native computer operation projections and exact shared physical reservations."""

from contextlib import contextmanager

from psycopg import Error

from branespace.data_layer.common.agent_custody.computer.operation_rules import (
    require_live_parents,
    reservation_for,
    revalidate,
    unavailable,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.postgresql.computer.records import (
    _RUN_OPERATION_COLUMNS,
    _RUN_OPERATION_COLUMNS_SQL,
)
from branespace.data_layer.postgresql.computer.terminal_reads import (
    PostgreSQLSequentialComputerOperationReader,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SequentialRunComputerExecutionIntent,
    SequentialRunComputerExecutionTerminal,
    SequentialRunComputerOperationRecord,
    SequentialRunComputerOperationState,
    create_intent_sequential_run_computer_operation,
    terminalize_sequential_run_computer_operation,
)
from branespace.kernel.ports.agents.sequential_computer_executions import (
    SequentialRunComputerExecutionCompareAndSetError,
    SequentialRunComputerExecutionResourceLockedError,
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

    def _participants(self):
        for participant in (self._delegations, self._runtime, self._events, self._history):
            if (
                participant._connection is not self._connection
                or participant._transactions is not self._transactions
            ):
                raise TransactionScopeError(
                    "Computer operation participant belongs to another session."
                )

    @contextmanager
    def _snapshot(self):
        try:
            self._participants()
            with super()._snapshot():
                self._history.require_current(self._expected_history)
                yield
        except TransactionScopeError:
            unavailable()

    def _writer(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._participants()
        self._history.require_current(self._expected_history, scope=scope)

    def _event(self, event_id, event_type):
        event = self._events.get_event(event_id)
        if (
            event is None
            or event.event_type != event_type
            or event.source != SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE
        ):
            unavailable()
        return event

    def _intent(self, operation):
        event = self._event(
            operation.payload["intent_event_id"], SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE
        )
        try:
            intent = SequentialRunComputerExecutionIntent(event.payload)
            exact = create_intent_sequential_run_computer_operation(
                intent=intent, intent_event_id=event.id
            )
        except TypeError, ValueError:
            unavailable()
        if operation != exact:
            unavailable()
        return event, intent

    def create_intent_operation(self, *, scope, operation):
        self._writer(scope)
        exact = revalidate(operation)
        if exact.state is not SequentialRunComputerOperationState.INTENT_RECORDED:
            unavailable()
        event, _ = self._intent(exact)
        value = exact.payload
        require_live_parents(
            exact,
            delegation=self._delegations.get(value["delegation_id"]),
            job=self._runtime.get_job(value["job_id"]),
            run=self._runtime.get_run(value["run_id"]),
            move=self._runtime.get_move(value["move_id"]),
            intent_event=event,
        )
        reservation = reservation_for(exact)
        current = self.get_physical_resource_reservation(reservation.physical_resource_lock_id)
        if current is not None:
            if current == reservation:
                unavailable()
            raise SequentialRunComputerExecutionResourceLockedError(
                "Computer resource is already reserved."
            )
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
        if lock is None or tuple(lock.values()) != _lock_values(reservation):
            unavailable()
        if (
            self.get_physical_resource_reservation(reservation.physical_resource_lock_id)
            != reservation
        ):
            unavailable()
        return self._readback(exact, row)

    def terminalize_operation(self, *, scope, expected, replacement):
        self._writer(scope)
        before, after = revalidate(expected), revalidate(replacement)
        if before.state is not SequentialRunComputerOperationState.INTENT_RECORDED:
            unavailable()
        intent_event, _ = self._intent(before)
        event = self._event(
            after.payload["terminal_event_id"], SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE
        )
        try:
            derived = terminalize_sequential_run_computer_operation(
                before,
                terminal=SequentialRunComputerExecutionTerminal(event.payload),
                terminal_event_id=event.id,
            )
        except TypeError, ValueError:
            unavailable()
        if (
            derived != after
            or event.actor_id != intent_event.actor_id
            or event.sequence <= intent_event.sequence
        ):
            unavailable()
        if self.get_operation(before.operation_id) != before:
            raise SequentialRunComputerExecutionCompareAndSetError(
                "Computer operation has changed."
            )
        reservation = reservation_for(before)
        if (
            self.get_physical_resource_reservation(reservation.physical_resource_lock_id)
            != reservation
        ):
            unavailable()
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
        if lock is None or tuple(lock.values()) != _lock_values(reservation):
            unavailable()
        if (
            self.get_physical_resource_reservation(reservation.physical_resource_lock_id)
            is not None
        ):
            unavailable()
        return self._readback(after, row)

    def _readback(self, expected, row):
        try:
            returned = (
                None
                if row is None
                else SequentialRunComputerOperationRecord(
                    {key: row[key] for key in _RUN_OPERATION_COLUMNS}
                )
            )
        except KeyError, TypeError, ValueError:
            unavailable()
        if returned != expected or self.get_operation(expected.operation_id) != expected:
            unavailable()
        return expected


def _values(record):
    return tuple(record.payload[key] for key in _RUN_OPERATION_COLUMNS)


def _lock_values(reservation):
    return (
        reservation.physical_resource_lock_id,
        reservation.operation_schema_id,
        reservation.operation_id,
        reservation.reserved_at,
    )
