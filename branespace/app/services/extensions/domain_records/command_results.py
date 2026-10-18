"""Canonical CRUD result projection shared by the existing command paths."""

from __future__ import annotations

from typing import Any

from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.domain_records.dtos import DomainRecordMutationResult
from branespace.kernel.domain.domain_records.projections import (
    DomainRecordCurrentRow,
    DomainRecordLifecycleState,
    DomainRecordProjectionConflict,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
)
from branespace.kernel.ports.extensions.domain_records import DomainRecordProjectionStore

DOMAIN_RECORD_CREATE_COMMAND = "domain.record.create"
DOMAIN_RECORD_REPLACE_COMMAND = "domain.record.replace"
DOMAIN_RECORD_TOMBSTONE_COMMAND = "domain.record.tombstone"
DOMAIN_RECORD_EVENT_SOURCE = "kernel.domain_records"

_KNOWN_FAILURES = frozenset(("not_found", "revision_conflict", "already_tombstoned"))


def _duplicate_result(
    reservation: CommandIdempotencyReservationResult,
    *,
    activated: ActivatedDomainRecordType,
    action_id: str,
    events,
    projections: DomainRecordProjectionStore,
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
    current = None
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
        # Establish private custody before following a receipt's event pointer.
        if current is None:
            raise DomainRecordProjectionConflict("The private record receipt is unavailable.")
        expected_type = {
            DOMAIN_RECORD_CREATE_COMMAND: activated.declaration.created_event_type,
            DOMAIN_RECORD_REPLACE_COMMAND: activated.declaration.replaced_event_type,
            DOMAIN_RECORD_TOMBSTONE_COMMAND: activated.declaration.tombstoned_event_type,
        }.get(record.scope.command_name)
        event = events.get_event(record.trace_event_id)
        if (
            event is None
            or event.sequence != record.trace_event_sequence
            or event.source != DOMAIN_RECORD_EVENT_SOURCE
            or expected_type is None
            or event.event_type != expected_type
            or event.payload.get("schema_version") != 1
            or event.payload.get("record_id") != current.record_id
            or event.payload.get("action_id") != action_id
            or event.payload.get("declaring_plugin_id") != activated.declaring_plugin_id
            or event.payload.get("record_type_id") != activated.declaration.record_type_id
            or event.payload.get("declaration_digest") != activated.declaration_digest
            or type(event.payload.get("revision")) is not int
            or not 1 <= event.payload["revision"] <= current.revision
        ):
            raise DomainRecordProjectionConflict("The record receipt does not match its fact.")
        revision = event.payload["revision"]
        lifecycle_state = (
            DomainRecordLifecycleState.TOMBSTONED.value
            if event.event_type == activated.declaration.tombstoned_event_type
            else DomainRecordLifecycleState.ACTIVE.value
        )
    elif state == "duplicate_completed":
        raise DomainRecordProjectionConflict("The completed record receipt has no fact.")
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


def _lifecycle_payload(
    *,
    activated: ActivatedDomainRecordType,
    action_id: str,
    record_id: str,
    revision: int,
    version_id: str,
    content_object_id: str,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "declaring_plugin_id": activated.declaring_plugin_id,
        "record_type_id": activated.declaration.record_type_id,
        "declaration_digest": activated.declaration_digest,
        "action_id": action_id,
        "record_id": record_id,
        "revision": revision,
        "version_brane_id": version_id,
        "content_object_id": content_object_id,
    }
