"""Canonical permanent deletion continuity for the currently admitted history."""

from branespace.data_layer.common.agent_custody.graph_sets.exclusions import (
    _identities,
    _participants,
    verify_exclusions,
)
from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.data_layer.sqlite.runtime.history import (
    SQLiteHistoryReader,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.events.store import event_from_row as _event
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.sessions.deletion import (
    RESTORED_DELETION_BRANE,
    RESTORED_DELETION_EVENT,
    RESTORED_DELETION_RELATION,
)
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)

_SOURCE = "kernel.storage"
_MAX_RECORDS = 10000


def _read_exclusions(connection, transactions):
    """Validate the entire bounded set, including absent/corrupt projection rows.

    Reading a resource cannot turn a missing exclusion index into permission.
    Caller owns a coherent read snapshot or writer; no admission is created here.
    """
    from branespace.data_layer.common.transactions.admission_rows import observed_visit_heads

    reader = SQLiteHistoryReader(connection, transactions)
    current = reader.current()
    if current.transition_event_id is None:
        heads = observed_visit_heads(reader, "history")
        if heads is not None:
            if heads[1]:
                raise CoreStorageUnavailable(
                    "Permanent exclusion has no admitted history transition."
                )
            return ()
        orphan = connection.execute(
            "SELECT 1 FROM core_history_deletion_exclusions UNION ALL "
            "SELECT 1 FROM events WHERE event_type=? LIMIT 1",
            (RESTORED_DELETION_EVENT,),
        ).fetchone()
        if orphan is not None:
            raise CoreStorageUnavailable("Permanent exclusion has no admitted history transition.")
        return ()
    events = SQLiteEventStore(connection)
    rows = connection.execute(
        "SELECT * FROM events WHERE event_type = ? "
        "AND json_extract(payload_json, '$.history_id') = ? ORDER BY sequence LIMIT ?",
        (RESTORED_DELETION_EVENT, current.history_id, _MAX_RECORDS + 1),
    ).fetchall()
    projections = connection.execute(
        "SELECT * FROM core_history_deletion_exclusions WHERE history_id = ? "
        "ORDER BY conversation_id LIMIT ?",
        (current.history_id, _MAX_RECORDS + 1),
    ).fetchall()
    if len(rows) > _MAX_RECORDS or len(rows) != len(projections):
        raise CoreStorageUnavailable("Permanent exclusion inventory is unavailable.")
    indexed = {row["conversation_id"]: dict(row) for row in projections}
    branes = SQLiteBraneStore(connection)
    relations = SQLiteRelationStore(connection)
    return verify_exclusions(
        current,
        (_event(item) for item in rows),
        indexed,
        branes=branes,
        relations=relations,
        events=events,
    )


def current_exclusions(connection, transactions):
    """Share canonical exclusions only within the exact unchanged native phase."""
    phase = getattr(transactions, "_storage_phase", None)
    if phase is not None and phase.scope is not None:
        return _read_exclusions(connection, transactions)
    reader = SQLiteHistoryReader(connection, transactions)
    return read_observed_record(
        reader,
        participant="history",
        key="permanent_exclusions",
        read=lambda: _read_exclusions(connection, transactions),
    )


def excluded_conversation_ids(connection, transactions):
    return tuple(
        value.deletion.conversation_id for value in current_exclusions(connection, transactions)
    )


def publish_exclusions(session, scope, *, transition, retention):
    """Stage the exact captured exclusion set after history publication, in its writer.

    The owning application authenticates the protected retained artifact and
    exact restore intent. This adapter grants no replacement or restore authority.
    """
    from branespace.kernel.domain.substrate.storage import CoreRestoreRetention

    session.require_participants(scope)
    current = session.history.current(scope=scope)
    if (
        type(retention) is not CoreRestoreRetention
        or transition.identity != retention.history.identity
        or transition.departed_history_id != retention.history.history_id
        or current.history_id != transition.history_id
        or current.transition_digest != transition.digest
        or (
            transition.backup_history_id,
            transition.backup_event_id,
            transition.backup_event_sequence,
        )
        != (retention.backup_history_id, retention.backup_event_id, retention.backup_event_sequence)
        or (transition.tail_digest, transition.review_digest, transition.exclusions_digest)
        != (retention.tail_digest, retention.review_digest, retention.exclusions_digest)
    ):
        raise CoreStorageUnavailable("Permanent exclusions differ from retained restore custody.")
    connection = session._connection
    prior = connection.execute(
        "SELECT 1 FROM events WHERE event_type = ? AND "
        "json_extract(payload_json, '$.history_id') = ? LIMIT 1",
        (RESTORED_DELETION_EVENT, current.history_id),
    ).fetchone()
    if prior is not None:
        if current_exclusions(connection, session.transactions) != retention.exclusions:
            raise CoreStorageUnavailable("Permanent exclusions were published differently.")
        return
    for value in retention.exclusions:
        brane_id, relation_id = _identities(current.history_id, value.deletion.conversation_id)
        created = session.events.append(
            event_type=BRANE_CREATED_EVENT_TYPE,
            source=BRANE_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload={"brane_id": brane_id, "brane_type": RESTORED_DELETION_BRANE},
        )
        session.branes.create_brane(
            brane_id=brane_id, brane_type=RESTORED_DELETION_BRANE, source_event_id=created.id
        )
        event = session.events.append(
            event_type=RESTORED_DELETION_EVENT,
            source=_SOURCE,
            actor_id="local.node.operator",
            payload={
                "schema_version": 1,
                "history_id": current.history_id,
                "transition_event_id": current.transition_event_id,
                "exclusion": value.payload(),
            },
        )
        session.relations.create_relation(
            relation_id=relation_id,
            relation_type=RESTORED_DELETION_RELATION,
            participants=_participants(current.history_id, brane_id),
            source_event_id=event.id,
        )
        connection.execute(
            "INSERT INTO core_history_deletion_exclusions "
            "(history_id, conversation_id, source_event_id, payload_digest) VALUES (?,?,?,?)",
            (
                current.history_id,
                value.deletion.conversation_id,
                event.id,
                storage_payload_digest(value.payload()),
            ),
        )
    if current_exclusions(connection, session.transactions) != retention.exclusions:
        raise CoreStorageUnavailable("Permanent exclusion publication was not confirmed.")


def cleanup_cutoff(connection, transactions):
    current = SQLiteHistoryReader(connection, transactions).current()
    return current.transition_sequence or 0
