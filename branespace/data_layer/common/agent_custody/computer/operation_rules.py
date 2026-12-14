"""Native operation projection coherence; canonical domain transitions own meaning."""

from branespace.data_layer.common.agent_custody.computer.execution_records import (
    _RUN_OPERATION_COLUMNS,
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
    validate_sequential_run_computer_operation_record_payload,
)
from branespace.kernel.ports.agents.sequential_computer_executions import (
    ComputerExecutionPhysicalResourceReservation,
    SequentialRunComputerExecutionCompareAndSetError,
    SequentialRunComputerExecutionPersistenceError,
    SequentialRunComputerExecutionResourceLockedError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def unavailable():
    raise SequentialRunComputerExecutionPersistenceError("Computer operation is unavailable.")


def revalidate(value):
    if type(value) is not SequentialRunComputerOperationRecord:
        unavailable()
    try:
        exact = SequentialRunComputerOperationRecord(
            validate_sequential_run_computer_operation_record_payload(value.payload)
        )
    except TypeError, ValueError:
        unavailable()
    if exact != value:
        unavailable()
    return exact


def reservation_for(operation):
    value = operation.payload
    return ComputerExecutionPhysicalResourceReservation(
        value["physical_resource_lock_id"],
        value["schema_id"],
        value["operation_id"],
        value["created_at"],
    )


def require_live_parents(operation, *, delegation, job, run, move, intent_event):
    if any(value is None for value in (delegation, job, run, move)):
        unavailable()
    value, authority = operation.payload, delegation.scope.payload
    if (
        delegation.state.value not in {"active", "exhausted"}
        or delegation.active_operation_id != operation.operation_id
        or delegation.allowance_reserved != value["allowance_ordinal"]
        or delegation.next_allowance_ordinal != value["allowance_ordinal"] + 1
        or delegation.delegation_scope_digest != value["delegation_scope_digest"]
        or any(
            value[key] != authority[key]
            for key in (
                "invocation_id",
                "job_id",
                "run_id",
                "delegation_id",
                "physical_resource_lock_id",
                "policy_digest",
                "limits_digest",
                "plan_commitment",
            )
        )
        or value["binding_digest"] != authority["computer_binding_digest"]
        or job.id != value["job_id"]
        or job.job_type != "agent.run.v1"
        or job.state.value != "running"
        or run.job_id != job.id
        or run.id != value["run_id"]
        or run.state.value != "running"
        or move.id != value["move_id"]
        or move.run_id != run.id
        or move.sequence != value["move_sequence"]
        or move.move_type != "agent.run.computer_execution.v1"
        or move.state.value != "running"
        or intent_event.actor_id != job.payload.get("agent_provider_plugin_id")
    ):
        unavailable()


def operation_values(record):
    return tuple(record.payload[key] for key in _RUN_OPERATION_COLUMNS)


def lock_values(reservation):
    return (
        reservation.physical_resource_lock_id,
        reservation.operation_schema_id,
        reservation.operation_id,
        reservation.reserved_at,
    )


def _participants(self):
    for participant in (self._delegations, self._runtime, self._events, self._history):
        if (
            participant._connection is not self._connection
            or participant._transactions is not self._transactions
        ):
            raise TransactionScopeError(
                "Computer operation participant belongs to another session."
            )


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


def prepare_intent_operation_create(store, *, scope, operation):
    store._writer(scope)
    exact = revalidate(operation)
    if exact.state is not SequentialRunComputerOperationState.INTENT_RECORDED:
        unavailable()
    event, _ = store._intent(exact)
    value = exact.payload
    require_live_parents(
        exact,
        delegation=store._delegations.get(value["delegation_id"]),
        job=store._runtime.get_job(value["job_id"]),
        run=store._runtime.get_run(value["run_id"]),
        move=store._runtime.get_move(value["move_id"]),
        intent_event=event,
    )
    reservation = reservation_for(exact)
    current = store.get_physical_resource_reservation(reservation.physical_resource_lock_id)
    if current is not None:
        if current == reservation:
            unavailable()
        raise SequentialRunComputerExecutionResourceLockedError(
            "Computer resource is already reserved."
        )
    return exact, reservation


def verify_created_operation_readback(store, *, exact, reservation, row, lock):
    if lock is None or tuple(lock.values()) != lock_values(reservation):
        unavailable()
    if (
        store.get_physical_resource_reservation(reservation.physical_resource_lock_id)
        != reservation
    ):
        unavailable()
    return store._readback(exact, row)


def prepare_operation_terminalize(store, *, scope, expected, replacement):
    store._writer(scope)
    before, after = revalidate(expected), revalidate(replacement)
    if before.state is not SequentialRunComputerOperationState.INTENT_RECORDED:
        unavailable()
    intent_event, _ = store._intent(before)
    event = store._event(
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
    if store.get_operation(before.operation_id) != before:
        raise SequentialRunComputerExecutionCompareAndSetError("Computer operation has changed.")
    reservation = reservation_for(before)
    if (
        store.get_physical_resource_reservation(reservation.physical_resource_lock_id)
        != reservation
    ):
        unavailable()
    return before, after, event, reservation


def verify_terminalized_operation_readback(store, *, after, reservation, row, lock):
    if lock is None or tuple(lock.values()) != lock_values(reservation):
        unavailable()
    if store.get_physical_resource_reservation(reservation.physical_resource_lock_id) is not None:
        unavailable()
    return store._readback(after, row)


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
