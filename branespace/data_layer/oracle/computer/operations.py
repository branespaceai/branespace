"""Native computer operation projections and exact shared physical reservations."""

from contextlib import contextmanager

from oracledb import Error

from branespace.data_layer.common.agent_custody.computer.operation_rules import (
    require_live_parents,
    reservation_for,
    revalidate,
    unavailable,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.oracle.computer.records import _RUN_OPERATION_COLUMNS
from branespace.data_layer.oracle.computer.terminal_reads import (
    OracleSequentialComputerOperationReader,
)
from branespace.data_layer.oracle.database.mutations import mutate_returning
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
        return (event, intent)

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
        before, after = (revalidate(expected), revalidate(replacement))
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
