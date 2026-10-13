"""Bounded content-free restore review from one complete native event snapshot."""

import hashlib
from contextlib import closing
from dataclasses import asdict
from uuid import UUID

from branespace.data_layer.mysql.database.snapshot import MySQLSnapshot, _part, _value
from branespace.data_layer.mysql.database.statements import iter_rows
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.data_layer.mysql.relevance.queries import MySQLRelevanceQueryOperationStore
from branespace.data_layer.mysql.runtime.exclusions import current_exclusions
from branespace.data_layer.mysql.runtime.history import MySQLHistoryReader, MySQLHistoryStore
from branespace.data_layer.mysql.substrate.events import MySQLEventStore, _event
from branespace.kernel.domain.agents.sessions.deletion import (
    TURN_DELETION_EVENT_TYPES,
    ConversationDeletion,
    PermanentDeletionExclusion,
    require_deletion_provenance,
)
from branespace.kernel.domain.agents.sessions.session_turns import AGENT_SESSION_DELETED_EVENT_TYPE
from branespace.kernel.domain.relevance.query_history import (
    QUERY_OPERATION_BRANE,
    QUERY_OPERATION_EVENT,
    QUERY_OPERATION_SOURCE,
    query_record_from_event,
)
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationValidationError,
)
from branespace.kernel.domain.substrate.storage import (
    MAX_RETAINED_RECORDS,
    CoreRestoreRetention,
    CoreStorageUnavailable,
    RetainedWorkFact,
    storage_payload_digest,
)
from branespace.kernel.domain.substrate.storage import (
    RETAINED_QUERY_TERMINAL_STATES as _QUERY_TERMINAL,
)
from branespace.kernel.domain.substrate.storage import RETAINED_TERMINAL_STATES as _TERMINAL
from branespace.kernel.domain.substrate.storage import RETAINED_WORK_REFERENCES as _RELATED


def _uuid(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise CoreStorageUnavailable("Retained work identity is invalid.")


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


def _require_query_custody(snapshot, transactions):
    """Inspect each query once, including missing rows, facts or branes, in this snapshot."""
    queries = MySQLRelevanceQueryOperationStore(snapshot._connection, transactions)
    seen = set()
    with closing(
        iter_rows(
            snapshot._connection,
            (
                "SELECT operation_id AS operation_id FROM relevance_query_operations UNION "
                "ALL SELECT (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
                "'$.operation_id')) COLLATE utf8mb4_0900_bin) NOT IN "
                "('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.operation_id')) COLLATE utf8mb4_0900_bin) END) FROM events WHERE "
                "event_type=%(1)s OR source=%(2)s UNION ALL SELECT id FROM branes WHERE "
                "brane_type=%(3)s"
            ),
            (QUERY_OPERATION_EVENT, QUERY_OPERATION_SOURCE, QUERY_OPERATION_BRANE),
        )
    ) as cursor:
        for row in cursor:
            snapshot.require_open()
            if row["operation_id"] in seen:
                continue
            try:
                if row["operation_id"] is not None and queries.get(row["operation_id"]) is not None:
                    seen.add(row["operation_id"])
                    continue
            except RelevanceQueryOperationValidationError:
                pass
            raise CoreStorageUnavailable("Retained query custody is inconsistent.")


def capture_retained_tail(snapshot, *, backup_history_id, backup_event_id, backup_event_sequence):
    """Hash every canonical event; retain only bounded newer/unresolved work and deletions.

    The native safety archive separately preserves the complete departed data.
    Hashing payloads does not copy them into this operator review artifact.
    """
    if type(snapshot) is not MySQLSnapshot:
        raise CoreStorageUnavailable("Retained capture requires its exact native snapshot.")
    snapshot.require_open()
    connection, history = (snapshot._connection, snapshot.history)
    transactions = snapshot._transactions
    MySQLHistoryReader(connection, transactions).require_current(history)
    _uuid(backup_history_id)
    _uuid(backup_event_id)
    if type(backup_event_sequence) is not int or backup_event_sequence < 1:
        raise CoreStorageUnavailable("Backup prefix is invalid.")
    _require_query_custody(snapshot, transactions)
    events = MySQLEventStore(connection, transactions)
    backup_event = events.get_event(backup_event_id)
    boundary = 0
    if backup_event is not None:
        if backup_event.sequence != backup_event_sequence:
            raise CoreStorageUnavailable("Backup event identity has conflicting sequence.")
        MySQLHistoryReader(connection, transactions).require_fact_history(
            backup_history_id, backup_event_sequence
        )
        boundary = backup_event_sequence
    head = native_row(connection, "SELECT id,sequence FROM events ORDER BY sequence DESC LIMIT 1")
    count_expected = native_row(connection, "SELECT COUNT(*) AS total FROM events")["total"]
    allocator = native_row(
        connection, "SELECT event_head FROM core_write_serialization WHERE singleton=1"
    )
    if head is None or allocator is None or head["sequence"] != allocator["event_head"]:
        raise CoreStorageUnavailable("Retained event prefix is inconsistent.")
    prior_exclusions = current_exclusions(connection, transactions)
    exclusions = {item.deletion.conversation_id: item for item in prior_exclusions}
    deleted, review = (set(), {})
    digest, count, previous = (hashlib.sha256(), 0, 0)
    history_store = MySQLHistoryStore(connection, transactions)
    with closing(iter_rows(connection, "SELECT * FROM events ORDER BY sequence")) as cursor:
        for row in cursor:
            if count % 32 == 0:
                snapshot.require_open()
            event = _event(row)
            if event.sequence <= previous:
                raise CoreStorageUnavailable("Retained event order is inconsistent.")
            event_digest = hashlib.sha256()
            for name in (
                "sequence",
                "id",
                "event_type",
                "actor_id",
                "source",
                "payload_json",
                "created_at",
            ):
                _part(event_digest, _value(row[name]))
            _part(digest, event_digest.digest())
            count, previous = (count + 1, event.sequence)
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
                    value = RetainedWorkFact(
                        **{**asdict(value), "history_id": fact_history.history_id}
                    )
                    review[key] = value
            if event.event_type == AGENT_SESSION_DELETED_EVENT_TYPE:
                record = _deletion(connection, events, event)
                resource = record.conversation_id
                if resource in deleted:
                    raise CoreStorageUnavailable("Permanent deletion provenance is ambiguous.")
                deleted.add(resource)
                creation, ownership = (
                    events.get_event(record.conversation_event_id),
                    events.get_event(record.ownership_event_id),
                )
                fact_history = history_store._inspect(
                    history.identity.store_id, at_sequence=event.sequence
                )
                value = PermanentDeletionExclusion(
                    fact_history.history_id,
                    record,
                    event.sequence,
                    storage_payload_digest(
                        [_event_payload(item) for item in (creation, ownership, event)]
                    ),
                )
                if resource in exclusions and exclusions[resource] != value:
                    raise CoreStorageUnavailable(
                        "Permanent deletion exclusion conflicts with its source."
                    )
                exclusions[resource] = value
            if len(review) + len(exclusions) > MAX_RETAINED_RECORDS:
                raise CoreStorageUnavailable("Restore review exceeds its supported record bound.")
    projected = {
        row["conversation_id"]
        for row in native_rows(
            connection, "SELECT conversation_id FROM private_conversation_deletions"
        )
    }
    if deleted != projected or count != count_expected or previous != head["sequence"]:
        raise CoreStorageUnavailable("Retained canonical inventory is incomplete.")
    snapshot.require_open()
    return CoreRestoreRetention(
        history,
        backup_history_id,
        backup_event_id,
        backup_event_sequence,
        head["id"],
        head["sequence"],
        count,
        digest.hexdigest(),
        tuple(sorted(review.values(), key=lambda item: (item.kind, item.record_id))),
        tuple(sorted(exclusions.values(), key=lambda item: item.deletion.conversation_id)),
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


def _deletion(connection, events, event):
    row = native_row(
        connection,
        "SELECT * FROM private_conversation_deletions WHERE deletion_event_id=%(1)s",
        (event.id,),
    )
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
