"""Content-free restore review facts shared by the five native event snapshots."""

from dataclasses import asdict
from uuid import UUID

from branespace.kernel.domain.agents.sessions.deletion import (
    TURN_DELETION_EVENT_TYPES,
    ConversationDeletion,
    PermanentDeletionExclusion,
    require_deletion_provenance,
)
from branespace.kernel.domain.relevance.query_history import (
    QUERY_OPERATION_EVENT,
    QUERY_OPERATION_SOURCE,
    query_record_from_event,
)
from branespace.kernel.domain.substrate.storage import (
    RETAINED_QUERY_TERMINAL_STATES as _QUERY_TERMINAL,
)
from branespace.kernel.domain.substrate.storage import RETAINED_TERMINAL_STATES as _TERMINAL
from branespace.kernel.domain.substrate.storage import RETAINED_WORK_REFERENCES as _RELATED
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    RetainedWorkFact,
    storage_payload_digest,
)

_EVENT_DIGEST_FIELDS = (
    "sequence",
    "id",
    "event_type",
    "actor_id",
    "source",
    "payload_json",
    "created_at",
)


def _uuid(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise CoreStorageUnavailable("Retained work identity is invalid.")


def _require_backup_prefix(backup_history_id, backup_event_id, backup_event_sequence):
    _uuid(backup_history_id)
    _uuid(backup_event_id)
    if type(backup_event_sequence) is not int or backup_event_sequence < 1:
        raise CoreStorageUnavailable("Backup prefix is invalid.")


def _work(event, history_id, event_digest):
    payload = event.payload
    if event.event_type == QUERY_OPERATION_EVENT or event.source == QUERY_OPERATION_SOURCE:
        record = query_record_from_event(event)
        related = (("operation_id", record.operation_id),)
        if record.focus_session_id is not None:
            related += (("session_id", record.focus_session_id),)
        return RetainedWorkFact(
            history_id,
            "relevance_query",
            record.operation_id,
            event.id,
            event.sequence,
            record.state.value,
            event_digest,
            related,
        )
    kind = identity = state = None
    for candidate in ("job", "run", "move"):
        if event.event_type in {f"kernel.{candidate}.created", f"kernel.{candidate}.state_changed"}:
            if event.source != "kernel.runtime":
                raise CoreStorageUnavailable("Retained runtime facts have inconsistent provenance.")
            kind, identity = (candidate, payload.get(candidate + "_id"))
            state = payload.get("to_state", payload.get("state"))
    if event.event_type in TURN_DELETION_EVENT_TYPES:
        if event.source != "kernel.conversation.runtime":
            raise CoreStorageUnavailable("Retained turn provenance is invalid.")
        kind, identity = ("turn", payload.get("turn_id"))
        suffix = event.event_type.rsplit(".", 1)[-1]
        state = {"accepted": "queued", "dispatch_started": "running"}.get(suffix, suffix)
    elif event.event_type == "kernel.conversation_inputs.updated":
        if event.source != "kernel.conversation_inputs":
            raise CoreStorageUnavailable("Retained input provenance is invalid.")
        kind, identity, state = ("input", payload.get("input_id"), payload.get("state"))
    elif event.event_type in {
        "kernel.identity.attempt_authority_retained.v1",
        "kernel.identity.attempt_authority_changed.v1",
    }:
        if event.source != "kernel.identity":
            raise CoreStorageUnavailable("Retained attempt provenance is invalid.")
        kind, identity, state = (
            "attempt_authority",
            payload.get("authority_id"),
            payload.get("custody_state"),
        )
        history_id = payload.get("history_id")
    if kind is None:
        return None
    return RetainedWorkFact(
        history_id,
        kind,
        identity,
        event.id,
        event.sequence,
        state,
        event_digest,
        tuple((key, payload[key]) for key in _RELATED if payload.get(key) is not None),
    )


def _event_payload(event):
    from branespace.kernel.domain.substrate.json_values import to_json_compatible

    return {
        "sequence": event.sequence,
        "id": event.id,
        "event_type": event.event_type,
        "actor_id": event.actor_id,
        "source": event.source,
        "payload": to_json_compatible(event.payload),
        "created_at": event.created_at,
    }


def _retain_work(review, event, event_digest, history, history_store, boundary):
    # Resolve history only for retained work/deletion facts, never by a
    # bare sequence compared across an absent backup branch.
    value = _work(event, history.history_id, event_digest.hexdigest())
    if value is not None:
        key = (value.kind, value.record_id)
        terminal = _QUERY_TERMINAL if value.kind == "relevance_query" else _TERMINAL
        if event.sequence <= boundary and value.state in terminal:
            review.pop(key, None)
        else:
            fact_history = history_store._inspect(
                history.identity.store_id, at_sequence=event.sequence
            )
            value = RetainedWorkFact(**{**asdict(value), "history_id": fact_history.history_id})
            review[key] = value


def _validated_deletion(row, events, event):
    if row is None:
        raise CoreStorageUnavailable("Permanent deletion projection is missing.")
    record = ConversationDeletion(**row)
    require_deletion_provenance(
        record,
        creation=events.get_event(record.conversation_event_id),
        ownership=events.get_event(record.ownership_event_id),
        deletion=event,
    )
    return record


def _retain_deletion(deleted, exclusions, record, event, events, history, history_store):
    resource = record.conversation_id
    if resource in deleted:
        raise CoreStorageUnavailable("Permanent deletion provenance is ambiguous.")
    deleted.add(resource)
    creation, ownership = (
        events.get_event(record.conversation_event_id),
        events.get_event(record.ownership_event_id),
    )
    fact_history = history_store._inspect(history.identity.store_id, at_sequence=event.sequence)
    value = PermanentDeletionExclusion(
        fact_history.history_id,
        record,
        event.sequence,
        storage_payload_digest([_event_payload(item) for item in (creation, ownership, event)]),
    )
    if resource in exclusions and exclusions[resource] != value:
        raise CoreStorageUnavailable("Permanent deletion exclusion conflicts with its source.")
    exclusions[resource] = value
