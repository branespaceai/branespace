"""Canonical CRUD result projection shared by the existing command paths."""

from __future__ import annotations

from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.domain_records.dtos import DomainRecordMutationResult
from branespace.data_layer.sqlite.extensions.domain_records.store import (
    DomainRecordCurrentRow,
    DomainRecordLifecycleState,
    SQLiteDomainRecordProjectionStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
)

_KNOWN_FAILURES = frozenset(("not_found", "revision_conflict", "already_tombstoned"))


def _duplicate_result(
    reservation: CommandIdempotencyReservationResult,
    *,
    activated: ActivatedDomainRecordType,
    action_id: str,
    events: SQLiteEventStore,
    projections: SQLiteDomainRecordProjectionStore,
) -> DomainRecordMutationResult:
    record = reservation.record
    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
        state = "idempotency_conflict"
    elif reservation.state is CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS:
        state = "duplicate_in_progress"
    elif reservation.state is CommandIdempotencyReservationState.DUPLICATE_FAILED:
        state = (
            record.failure_reason
            if record.failure_reason in _KNOWN_FAILURES
            else "duplicate_failed"
        )
    else:
        state = "duplicate_completed"
    revision: int | None = None
    lifecycle_state: str | None = None
    corpus_revision: int | None = None
    if record.invocation_id is not None:
        current = projections.get(
            declaring_plugin_id=activated.declaring_plugin_id,
            record_type_id=activated.declaration.record_type_id,
            record_id=record.invocation_id,
        )
        if current is not None:
            revision = current.revision
            lifecycle_state = current.lifecycle_state.value
            corpus_revision, _ = projections.corpus_revision()
    if record.trace_event_id is not None:
        event = events.get_event(record.trace_event_id)
        if event is not None:
            if type(event.payload.get("revision")) is int:
                revision = event.payload["revision"]
            if event.event_type == activated.declaration.tombstoned_event_type:
                lifecycle_state = DomainRecordLifecycleState.TOMBSTONED.value
            elif event.event_type in {
                activated.declaration.created_event_type,
                activated.declaration.replaced_event_type,
            }:
                lifecycle_state = DomainRecordLifecycleState.ACTIVE.value
    return DomainRecordMutationResult(
        declaring_plugin_id=activated.declaring_plugin_id,
        record_type_id=activated.declaration.record_type_id,
        declaration_digest=activated.declaration_digest,
        action_id=action_id,
        result_state=state,
        record_id=record.invocation_id,
        revision=revision,
        lifecycle_state=lifecycle_state,
        corpus_revision=corpus_revision,
        replayed=True,
    )


def _success_result(
    *,
    activated: ActivatedDomainRecordType,
    action_id: str,
    state: str,
    row: DomainRecordCurrentRow,
    corpus_revision: int,
) -> DomainRecordMutationResult:
    return DomainRecordMutationResult(
        declaring_plugin_id=activated.declaring_plugin_id,
        record_type_id=activated.declaration.record_type_id,
        declaration_digest=activated.declaration_digest,
        action_id=action_id,
        result_state=state,
        record_id=row.record_id,
        revision=row.revision,
        lifecycle_state=row.lifecycle_state.value,
        corpus_revision=corpus_revision,
        replayed=False,
    )


def _known_failure_result(
    *,
    activated: ActivatedDomainRecordType,
    action_id: str,
    state: str,
    record_id: str,
    revision: int | None,
    lifecycle_state: str | None,
) -> DomainRecordMutationResult:
    return DomainRecordMutationResult(
        declaring_plugin_id=activated.declaring_plugin_id,
        record_type_id=activated.declaration.record_type_id,
        declaration_digest=activated.declaration_digest,
        action_id=action_id,
        result_state=state,
        record_id=record_id,
        revision=revision,
        lifecycle_state=lifecycle_state,
        corpus_revision=None,
        replayed=False,
    )
