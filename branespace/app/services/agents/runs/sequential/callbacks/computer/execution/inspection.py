"""Private, effect-free ADR-123 run-delegated operation inspection."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from uuid import RFC_4122, UUID

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.delegation_integrity import (
    inspection_sequential_delegation_revision_is_consistent,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_integrity import (
    SequentialMoveFactEvidence,
    SequentialTerminalIntegrityError,
    require_sequential_inspection_move_facts,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_OPERATION_INSPECTION_SCHEMA_ID,
    SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SequentialRunComputerOperationInspection,
    SequentialRunComputerOperationRecord,
    SequentialRunComputerOperationState,
    sequential_run_computer_operation_inspection_record,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    Job,
    JobState,
    Move,
    Run,
    RunState,
)
from branespace.kernel.domain.substrate.branes import Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.sequential_computer_executions import (
    ComputerExecutionPhysicalResourceReservation,
)


class SequentialRunComputerOperationInspectionUnavailable(RuntimeError):
    """The requested operation or its coherent snapshot could not be read."""


class SequentialRunComputerOperationInspectionStructuralInvalid(RuntimeError):
    """Readable operation evidence contradicts the canonical lifecycle."""


@dataclass(frozen=True, slots=True)
class SequentialRunComputerOperationInspectionSnapshot:
    operation: SequentialRunComputerOperationRecord
    job: Job | None
    run: Run | None
    move: Move | None
    delegation: SequentialRunDelegation | None
    active_operation: SequentialRunComputerOperationRecord | None
    events: tuple[Event, ...]
    move_lifecycle_events: tuple[Event, ...]
    relations: tuple[Relation, ...]
    reservation: ComputerExecutionPhysicalResourceReservation | None
    prior_computer_move_count: int
    completed_computer_move_count: int
    running_computer_move_count: int


class SequentialRunComputerOperationInspectionSnapshotReader(Protocol):
    def read_sequential_run_computer_operation_inspection_snapshot(
        self,
        *,
        operation_id: str,
    ) -> SequentialRunComputerOperationInspectionSnapshot | None: ...


class SequentialRunComputerOperationLiveCustodyProbe(Protocol):
    """Trusted process-local proof seam; absence always means unproven custody."""

    def owns_live_operation(
        self,
        *,
        operation_id: str,
        invocation_id: str,
        job_id: str,
        run_id: str,
        move_id: str,
    ) -> bool: ...


class SequentialRunComputerOperationInspector:
    """Classify one metadata-only operation snapshot without mutation or effect ports."""

    __slots__ = ("_custody", "_reader")

    def __init__(
        self,
        reader: SequentialRunComputerOperationInspectionSnapshotReader,
        *,
        live_custody: SequentialRunComputerOperationLiveCustodyProbe | None = None,
    ) -> None:
        if not callable(
            getattr(
                reader,
                "read_sequential_run_computer_operation_inspection_snapshot",
                None,
            )
        ):
            raise TypeError("run-delegated operation inspection reader is incomplete.")
        if live_custody is not None and not callable(
            getattr(live_custody, "owns_live_operation", None)
        ):
            raise TypeError("run-delegated operation custody probe is incomplete.")
        self._reader = reader
        self._custody = live_custody

    def inspect(
        self,
        *,
        operation_id: str,
    ) -> SequentialRunComputerOperationInspection:
        exact_id = _require_uuid("operation_id", operation_id)
        try:
            snapshot = self._reader.read_sequential_run_computer_operation_inspection_snapshot(
                operation_id=exact_id,
            )
        except SequentialRunComputerOperationInspectionStructuralInvalid:
            return _null_inspection(exact_id, validation_state="invalid")
        except SequentialRunComputerOperationInspectionUnavailable:
            return _null_inspection(exact_id, validation_state="unavailable")
        except Exception:
            return _null_inspection(exact_id, validation_state="unavailable")
        if snapshot is None:
            return _null_inspection(exact_id, validation_state="unavailable")
        try:
            operation = _require_canonical_snapshot(snapshot, requested_operation_id=exact_id)
        except SequentialRunComputerOperationInspectionStructuralInvalid:
            return _null_inspection(exact_id, validation_state="invalid")
        except Exception:
            return _null_inspection(exact_id, validation_state="invalid")
        record = sequential_run_computer_operation_inspection_record(operation)
        if operation.state is SequentialRunComputerOperationState.TERMINAL_RECORDED:
            return SequentialRunComputerOperationInspection(
                {
                    "schema_id": SEQUENTIAL_RUN_COMPUTER_OPERATION_INSPECTION_SCHEMA_ID,
                    "schema_version": 1,
                    "operation_id": exact_id,
                    "validation_state": "valid",
                    "reason_code": None,
                    "record": record,
                }
            )
        return SequentialRunComputerOperationInspection(
            {
                "schema_id": SEQUENTIAL_RUN_COMPUTER_OPERATION_INSPECTION_SCHEMA_ID,
                "schema_version": 1,
                "operation_id": exact_id,
                "validation_state": "incomplete",
                "reason_code": (
                    "operation_in_progress"
                    if self._has_live_custody(snapshot)
                    else "operation_outcome_unknown"
                ),
                "record": record,
            }
        )

    def _has_live_custody(
        self,
        snapshot: SequentialRunComputerOperationInspectionSnapshot,
    ) -> bool:
        operation = snapshot.operation
        delegation = snapshot.delegation
        if (
            self._custody is None
            or type(delegation) is not SequentialRunDelegation
            or delegation.state is SequentialRunDelegationState.QUARANTINED
        ):
            return False
        payload = operation.payload
        try:
            result = self._custody.owns_live_operation(
                operation_id=operation.operation_id,
                invocation_id=payload["invocation_id"],
                job_id=payload["job_id"],
                run_id=payload["run_id"],
                move_id=payload["move_id"],
            )
        except Exception:
            return False
        return result is True


def _require_canonical_snapshot(
    snapshot: SequentialRunComputerOperationInspectionSnapshot,
    *,
    requested_operation_id: str,
) -> SequentialRunComputerOperationRecord:
    if type(snapshot) is not SequentialRunComputerOperationInspectionSnapshot:
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation inspection snapshot is not exact."
        )
    operation = snapshot.operation
    job = snapshot.job
    run = snapshot.run
    move = snapshot.move
    delegation = snapshot.delegation
    if (
        type(operation) is not SequentialRunComputerOperationRecord
        or operation.operation_id != requested_operation_id
        or type(job) is not Job
        or type(run) is not Run
        or type(move) is not Move
        or type(delegation) is not SequentialRunDelegation
    ):
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation inspection lifecycle root is incomplete."
        )
    payload = operation.payload
    if (
        job.id != payload["job_id"]
        or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE
        or run.id != payload["run_id"]
        or run.job_id != job.id
        or move.id != payload["move_id"]
        or move.run_id != run.id
        or move.sequence != payload["move_sequence"]
        or move.move_type != SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE
        or delegation.delegation_id != payload["delegation_id"]
        or delegation.scope.job_id != job.id
        or delegation.scope.run_id != run.id
        or delegation.scope.invocation_id != payload["invocation_id"]
        or delegation.delegation_scope_digest != payload["delegation_scope_digest"]
        or delegation.scope.payload["physical_resource_lock_id"]
        != payload["physical_resource_lock_id"]
    ):
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation inspection lifecycle identity is contradictory."
        )
    if (job.state, run.state) not in {
        (JobState.RUNNING, RunState.RUNNING),
        (JobState.COMPLETED, RunState.COMPLETED),
        (JobState.FAILED, RunState.FAILED),
        (JobState.CANCELLED, RunState.CANCELLED),
    }:
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation inspection Job and Run states are contradictory."
        )
    if operation.state is SequentialRunComputerOperationState.INTENT_RECORDED and (
        job.state,
        run.state,
    ) != (JobState.RUNNING, RunState.RUNNING):
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "intent-only operation cannot belong to a terminal Run."
        )
    _require_lifecycle_state_matrix(job=job, run=run, delegation=delegation)
    try:
        metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    except Exception as exc:
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation inspection Job metadata is invalid."
        ) from exc
    if (
        metadata["invocation_id"] != payload["invocation_id"]
        or metadata["delegation_id"] != delegation.delegation_id
        or metadata["delegation_scope_digest"] != delegation.delegation_scope_digest
        or metadata["binding"]["computer_binding"]["physical_resource_lock_id"]
        != payload["physical_resource_lock_id"]
    ):
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation inspection Job metadata does not cross-link."
        )
    if (
        operation.state is SequentialRunComputerOperationState.INTENT_RECORDED
        and delegation.active_operation_id != operation.operation_id
    ):
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "intent operation is not the delegation's active operation."
        )
    _require_active_operation_snapshot(snapshot, delegation=delegation)
    _require_operation_fact_rows(snapshot, metadata=metadata, delegation=delegation)
    _require_move_lifecycle_events(snapshot, metadata=metadata)
    active_operation_id = (
        None if snapshot.active_operation is None else snapshot.active_operation.operation_id
    )
    if not inspection_sequential_delegation_revision_is_consistent(
        delegation,
        completed_computer_count=snapshot.completed_computer_move_count,
        running_computer_count=snapshot.running_computer_move_count,
        active_computer_operation_id=active_operation_id,
    ):
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation inspection delegation revision is contradictory."
        )
    return operation


def _require_operation_fact_rows(
    snapshot: SequentialRunComputerOperationInspectionSnapshot,
    *,
    metadata: object,
    delegation: SequentialRunDelegation,
) -> None:
    operation = snapshot.operation
    events = snapshot.events
    relations = snapshot.relations
    intents = tuple(
        event
        for event in events
        if event.event_type == SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE
    )
    terminals = tuple(
        event
        for event in events
        if event.event_type == SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE
    )
    expected_terminal_count = (
        1 if operation.state is SequentialRunComputerOperationState.TERMINAL_RECORDED else 0
    )
    if len(intents) != 1 or len(terminals) != expected_terminal_count:
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation inspection event cardinality is invalid."
        )
    reservation = snapshot.reservation
    operation_identity = (
        SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID,
        operation.operation_id,
    )
    reservation_identity = (
        None if reservation is None else (reservation.operation_schema_id, reservation.operation_id)
    )
    if operation.state is SequentialRunComputerOperationState.INTENT_RECORDED:
        expected_reservation = ComputerExecutionPhysicalResourceReservation(
            physical_resource_lock_id=operation.payload["physical_resource_lock_id"],
            operation_schema_id=SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID,
            operation_id=operation.operation_id,
            reserved_at=operation.payload["created_at"],
        )
        if reservation != expected_reservation:
            raise SequentialRunComputerOperationInspectionStructuralInvalid(
                "intent operation lacks its exact shared reservation."
            )
    elif snapshot.running_computer_move_count == 1:
        active_operation = snapshot.active_operation
        if type(active_operation) is not SequentialRunComputerOperationRecord:
            raise SequentialRunComputerOperationInspectionStructuralInvalid(
                "active successor operation projection is missing."
            )
        expected_active_reservation = ComputerExecutionPhysicalResourceReservation(
            physical_resource_lock_id=active_operation.payload["physical_resource_lock_id"],
            operation_schema_id=SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID,
            operation_id=active_operation.operation_id,
            reserved_at=active_operation.payload["created_at"],
        )
        if reservation != expected_active_reservation:
            raise SequentialRunComputerOperationInspectionStructuralInvalid(
                "active successor operation lacks its exact shared reservation."
            )
    elif reservation_identity == operation_identity:
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "terminal operation retained its shared reservation."
        )
    evidence = SequentialMoveFactEvidence(
        move=snapshot.move,  # type: ignore[arg-type]
        selection_event_id=None,
        intent_event_id=operation.payload["intent_event_id"],
        started_event_id=None,
        terminal_event_id=operation.payload["terminal_event_id"],
        trace_event_id=None,
        relation_id=None if len(relations) != 1 else relations[0].id,
        computer_operation=operation,
        computer_reservation_identity=reservation_identity,
    )
    try:
        require_sequential_inspection_move_facts(
            evidence=evidence,
            events=events,
            relations=_SnapshotRelations(relations),
            metadata=metadata,  # type: ignore[arg-type]
            delegation=delegation,
            prior_recall_move=None,
            prior_computer_move_count=snapshot.prior_computer_move_count,
        )
    except SequentialTerminalIntegrityError as exc:
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation inspection fact lineage is invalid."
        ) from exc


def _require_active_operation_snapshot(
    snapshot: SequentialRunComputerOperationInspectionSnapshot,
    *,
    delegation: SequentialRunDelegation,
) -> None:
    active = snapshot.active_operation
    running_count = snapshot.running_computer_move_count
    if running_count == 0:
        if active is not None:
            raise SequentialRunComputerOperationInspectionStructuralInvalid(
                "inactive delegation gained an active operation projection."
            )
        return
    if running_count != 1:
        return
    if type(active) is not SequentialRunComputerOperationRecord:
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "active operation projection is missing."
        )
    payload = active.payload
    scope = delegation.scope.payload
    if (
        active.state is not SequentialRunComputerOperationState.INTENT_RECORDED
        or active.operation_id != delegation.active_operation_id
        or payload["invocation_id"] != scope["invocation_id"]
        or payload["job_id"] != scope["job_id"]
        or payload["run_id"] != scope["run_id"]
        or payload["delegation_id"] != delegation.delegation_id
        or payload["delegation_scope_digest"] != delegation.delegation_scope_digest
        or payload["allowance_ordinal"] != delegation.allowance_reserved
        or payload["physical_resource_lock_id"] != scope["physical_resource_lock_id"]
        or payload["binding_digest"] != scope["computer_binding_digest"]
        or payload["policy_digest"] != scope["policy_digest"]
        or payload["limits_digest"] != scope["limits_digest"]
        or payload["plan_commitment"] != scope["plan_commitment"]
    ):
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "active operation projection does not cross-link."
        )


def _require_move_lifecycle_events(
    snapshot: SequentialRunComputerOperationInspectionSnapshot,
    *,
    metadata: object,
) -> None:
    operation = snapshot.operation
    move = snapshot.move
    if type(move) is not Move or not isinstance(metadata, Mapping):
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation Move lifecycle root is invalid."
        )
    lifecycle = snapshot.move_lifecycle_events
    created = tuple(event for event in lifecycle if event.event_type == MOVE_CREATED_EVENT_TYPE)
    transitions = tuple(
        event for event in lifecycle if event.event_type == MOVE_STATE_CHANGED_EVENT_TYPE
    )
    expected_transition_count = (
        2 if operation.state is SequentialRunComputerOperationState.TERMINAL_RECORDED else 1
    )
    if (
        type(lifecycle) is not tuple
        or any(type(event) is not Event for event in lifecycle)
        or len(created) != 1
        or len(transitions) != expected_transition_count
        or len(lifecycle) != expected_transition_count + 1
    ):
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation Move lifecycle event cardinality is invalid."
        )
    actor_id = metadata["agent_provider_plugin_id"]
    created_event = created[0]
    started = tuple(
        event
        for event in transitions
        if event.payload
        == {
            "move_id": move.id,
            "run_id": move.run_id,
            "from_state": "pending",
            "to_state": "running",
        }
    )
    completed = tuple(
        event
        for event in transitions
        if event.payload
        == {
            "move_id": move.id,
            "run_id": move.run_id,
            "from_state": "running",
            "to_state": "completed",
        }
    )
    expected_completed_count = int(
        operation.state is SequentialRunComputerOperationState.TERMINAL_RECORDED
    )
    if (
        created_event.payload
        != {
            "move_id": move.id,
            "run_id": move.run_id,
            "sequence": move.sequence,
            "move_type": move.move_type,
            "state": "pending",
            "payload": dict(move.payload),
        }
        or len(started) != 1
        or len(completed) != expected_completed_count
        or any(
            event.source != RUNTIME_EVENT_SOURCE or event.actor_id != actor_id
            for event in lifecycle
        )
    ):
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation Move lifecycle events are contradictory."
        )
    intent_event = next(
        event
        for event in snapshot.events
        if event.event_type == SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE
    )
    ordered = [created_event, started[0], intent_event]
    if expected_completed_count:
        terminal_event = next(
            event
            for event in snapshot.events
            if event.event_type == SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE
        )
        ordered.extend((terminal_event, completed[0]))
    if tuple(event.sequence for event in ordered) != tuple(
        sorted(event.sequence for event in ordered)
    ):
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation Move lifecycle events are out of order."
        )


def _require_lifecycle_state_matrix(
    *,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
) -> None:
    states = (job.state, run.state)
    terminal_reasons = {
        (JobState.COMPLETED, RunState.COMPLETED): (
            SequentialRunDelegationTerminalReason.RUN_COMPLETED
        ),
        (JobState.FAILED, RunState.FAILED): SequentialRunDelegationTerminalReason.RUN_FAILED,
        (JobState.CANCELLED, RunState.CANCELLED): (
            SequentialRunDelegationTerminalReason.RUN_CANCELLED
        ),
    }
    if states == (JobState.RUNNING, RunState.RUNNING):
        valid = delegation.state is not SequentialRunDelegationState.CLOSED
    else:
        expected_reason = terminal_reasons.get(states)
        valid = (
            expected_reason is not None
            and delegation.state is SequentialRunDelegationState.CLOSED
            and delegation.terminal_reason is expected_reason
            and delegation.active_operation_id is None
        )
    if not valid:
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "operation inspection lifecycle states are contradictory."
        )


class _SnapshotRelations:
    __slots__ = ("_relations",)

    def __init__(self, relations: tuple[Relation, ...]) -> None:
        self._relations = relations

    def get_relation(self, relation_id: str) -> Relation | None:
        matches = tuple(relation for relation in self._relations if relation.id == relation_id)
        return matches[0] if len(matches) == 1 else None

    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: tuple[str, ...],
        limit: int,
    ) -> tuple[Relation, ...]:
        if target_type != "move":
            return ()
        return tuple(
            relation
            for relation in self._relations
            if relation.relation_type in relation_types
            and any(
                participant.target_type.value == "move" and participant.target_id == target_id
                for participant in relation.participants
            )
        )[:limit]


def _null_inspection(
    operation_id: str,
    *,
    validation_state: str,
) -> SequentialRunComputerOperationInspection:
    return SequentialRunComputerOperationInspection(
        {
            "schema_id": SEQUENTIAL_RUN_COMPUTER_OPERATION_INSPECTION_SCHEMA_ID,
            "schema_version": 1,
            "operation_id": operation_id,
            "validation_state": validation_state,
            "reason_code": (
                "structural_invalid" if validation_state == "invalid" else "inspection_unavailable"
            ),
            "record": None,
        }
    )


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} must be a canonical RFC 4122 UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a canonical RFC 4122 UUID.") from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise ValueError(f"{field_name} must be a canonical RFC 4122 UUID.")
    return value
