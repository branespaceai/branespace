"""SQLite canonical history inspection and caller-owned operator receipts."""

from contextlib import contextmanager, nullcontext
from uuid import UUID, uuid5

from branespace.data_layer.sqlite.runtime.initialization import read_core_store_identity
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.storage import (
    CORE_ANCHOR_BRANE_TYPE,
    CORE_ANCHOR_ENROLLED_EVENT,
    CORE_ANCHOR_RELATION,
    CORE_HISTORY_BRANE_TYPE,
    CORE_HISTORY_RELATION,
    CORE_HISTORY_TRANSITION_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CoreAnchorEnrollment,
    CoreHistoryAdmission,
    CoreHistoryTransition,
    CoreStorageUnavailable,
    CoreStoreIdentity,
    storage_payload_digest,
)
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError


@contextmanager
def history_snapshot(connection):
    """Reuse a caller's snapshot/writer or acquire a coherent read snapshot."""
    with nullcontext() if connection.in_transaction else sqlite_read_snapshot(connection):
        yield


def _parse(event, kind):
    try:
        values = dict(event.payload)
        values["identity"] = CoreStoreIdentity(**values["identity"])
        result = (
            CoreHistoryTransition.from_payload(event.payload)
            if kind is CoreHistoryTransition
            else kind(**values)
        )
        if (
            event.source != CORE_STORE_EVENT_SOURCE
            or event.actor_id != "local.node.operator"
            or result.to_payload() != event.payload
        ):
            raise ValueError
        return result
    except ValueError, TypeError, KeyError:
        raise CoreStorageUnavailable("Core history contradicts canonical provenance.") from None


def _relation_id(receipt_id):
    return str(uuid5(UUID(receipt_id), "branespace.core-storage-receipt-owner.v1"))


def _participants(identity, receipt_id):
    return (
        RelationParticipant("store", RelationTargetType.BRANE, identity.store_id, 1),
        RelationParticipant("receipt", RelationTargetType.BRANE, receipt_id, 2),
    )


class SQLiteHistoryReader:
    """Ordinary readers expose no history mutator and grant no restore authority."""

    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    @contextmanager
    def _snapshot(self, scope):
        if scope is not None:
            self._transactions.require_active_for_connection(scope, connection=self._connection)
        with history_snapshot(self._connection):
            yield

    def current(self, *, scope=None):
        with self._snapshot(scope):
            return SQLiteHistoryStore(self._connection, self._transactions)._inspect()

    def require_fact_history(self, history_id, event_sequence, *, last_sequence=None, scope=None):
        historical = self.fact_history(event_sequence, last_sequence=last_sequence, scope=scope)
        if historical.history_id != history_id:
            raise CoreStorageUnavailable("Historical fact belongs to another history.")

    def fact_history(self, event_sequence, *, last_sequence=None, scope=None):
        """Native provenance lookup; the result never adopts history or grants dispatch."""
        last = event_sequence if last_sequence is None else last_sequence
        if (
            type(event_sequence) is not int
            or type(last) is not int
            or not 1 <= event_sequence <= last < 2**63
        ):
            raise CoreStorageUnavailable("Historical fact interval is invalid.")
        with self._snapshot(scope):
            current = self.current(scope=scope)
            count = self._connection.execute(
                "SELECT COUNT(*) FROM events WHERE sequence IN (?, ?)", (event_sequence, last)
            ).fetchone()[0]
            if count != len({event_sequence, last}):
                raise CoreStorageUnavailable("Historical fact is unavailable.")
            if current.transition_sequence is None or event_sequence >= current.transition_sequence:
                historical = current
            else:
                historical = SQLiteHistoryStore(self._connection, self._transactions)._inspect(
                    at_sequence=event_sequence
                )
            if (
                self._connection.execute(
                    "SELECT 1 FROM events WHERE event_type = ? AND sequence > ? "
                    "AND sequence <= ? LIMIT 1",
                    (CORE_HISTORY_TRANSITION_EVENT, event_sequence, last),
                ).fetchone()
                is not None
            ):
                raise CoreStorageUnavailable("Historical fact belongs to another history.")
            return historical

    def require_current(self, expected_history, *, scope=None):
        current = self.current(scope=scope)
        if expected_history is None:
            if current.anchor_id is not None:
                raise CoreStorageUnavailable("Enrolled storage requires exact history admission.")
        elif type(expected_history) is not CoreHistoryAdmission or current != expected_history:
            raise CoreStorageUnavailable("Core history differs from its admitted history.")
        return current


class SQLiteHistoryStore:
    """Native operator persistence; caller owns exclusion, transaction and external anchor."""

    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions
        self._events = SQLiteEventStore(connection)
        self._branes = SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)

    def _heads(self, at_sequence):
        cutoff = (2**63 - 1) if at_sequence is None else at_sequence
        anchors = self._connection.execute(
            "SELECT * FROM events WHERE event_type = ? ORDER BY sequence DESC LIMIT 2",
            (CORE_ANCHOR_ENROLLED_EVENT,),
        ).fetchall()
        transitions = self._connection.execute(
            "SELECT * FROM events WHERE event_type = ? AND sequence <= ? "
            "ORDER BY sequence DESC LIMIT 2",
            (CORE_HISTORY_TRANSITION_EVENT, cutoff),
        ).fetchall()
        projection = self._connection.execute(
            "SELECT (SELECT COUNT(*) FROM core_storage_history_receipts "
            "WHERE kind = 'anchor') AS anchor_count, "
            "EXISTS(SELECT 1 FROM core_storage_history_receipts) AS has_receipts, "
            "(SELECT r.source_event_id FROM core_storage_history_receipts r "
            "JOIN events e ON e.id = r.source_event_id WHERE r.kind = 'history' "
            "AND e.sequence <= ? ORDER BY e.sequence DESC LIMIT 1) AS latest_projection",
            (cutoff,),
        ).fetchone()
        return (
            tuple(map(event_from_row, anchors)),
            tuple(map(event_from_row, transitions)),
            projection,
        )

    def _projection(self, event, value, receipt_id, kind, brane_type, relation_type):
        row = self._connection.execute(
            "SELECT * FROM core_storage_history_receipts WHERE receipt_id = ?", (receipt_id,)
        ).fetchone()
        if row is None or dict(row) != {
            "receipt_id": receipt_id,
            "kind": kind,
            "source_event_id": event.id,
            "payload_digest": storage_payload_digest(value.to_payload()),
        }:
            raise CoreStorageUnavailable("Core history receipt projection is unavailable.")
        brane = self._branes.get_brane(receipt_id)
        created = None if brane is None else self._events.get_event(brane.source_event_id)
        relations = self._relations.list_relations_for_target_by_types(
            target_type="brane", target_id=receipt_id, relation_types=(relation_type,), limit=2
        )
        if (
            brane is None
            or brane.brane_type != brane_type
            or created is None
            or created.event_type != BRANE_CREATED_EVENT_TYPE
            or created.source != BRANE_EVENT_SOURCE
            or created.actor_id != "local.node.operator"
            or created.sequence >= event.sequence
            or created.payload != {"brane_id": receipt_id, "brane_type": brane_type}
            or len(relations) != 1
        ):
            raise CoreStorageUnavailable("Core history canonical graph is unavailable.")
        relation = relations[0]
        if (
            relation.id != _relation_id(receipt_id)
            or relation.source_event_id != event.id
            or relation.participants != _participants(value.identity, receipt_id)
            or relation.weight != 1.0
            or relation.schema_version != 1
        ):
            raise CoreStorageUnavailable("Core history ownership relation differs.")
        return created.sequence

    def _inspect(self, expected_store_id=None, *, at_sequence=None):
        identity = read_core_store_identity(self._connection)
        if expected_store_id is not None and identity.store_id != expected_store_id:
            raise CoreStorageUnavailable("Core history belongs to another store.")
        anchors, transitions, projection = self._heads(at_sequence)
        if not anchors:
            if transitions or projection["has_receipts"]:
                raise CoreStorageUnavailable("Core anchor canonical receipt is unavailable.")
            return CoreHistoryAdmission(identity, identity.history_id)
        if len(anchors) != 1 or projection["anchor_count"] != 1:
            raise CoreStorageUnavailable("Core anchor enrollment is ambiguous.")
        anchor = _parse(anchors[0], CoreAnchorEnrollment)
        if anchor.identity != identity:
            raise CoreStorageUnavailable("Core anchor belongs to another initialization.")
        self._projection(
            anchors[0],
            anchor,
            anchor.anchor_id,
            "anchor",
            CORE_ANCHOR_BRANE_TYPE,
            CORE_ANCHOR_RELATION,
        )
        if not transitions:
            if projection["latest_projection"] is not None:
                raise CoreStorageUnavailable("Core history canonical receipt is unavailable.")
            return CoreHistoryAdmission(
                identity,
                identity.history_id,
                anchor_id=anchor.anchor_id,
                anchor_digest=anchor.anchor_digest,
            )
        event = transitions[0]
        value = _parse(event, CoreHistoryTransition)
        if value.identity != identity or (value.anchor_id, value.anchor_digest) != (
            anchor.anchor_id,
            anchor.anchor_digest,
        ):
            raise CoreStorageUnavailable("Core history belongs to another anchor.")
        created_sequence = self._projection(
            event,
            value,
            value.history_id,
            "history",
            CORE_HISTORY_BRANE_TYPE,
            CORE_HISTORY_RELATION,
        )
        previous_history = (
            identity.history_id
            if len(transitions) == 1
            else _parse(transitions[1], CoreHistoryTransition).history_id
        )
        backup_head = self._events.get_event(value.backup_event_id)
        if (
            projection["latest_projection"] != event.id
            or value.backup_history_id != previous_history
            or backup_head is None
            or backup_head.sequence != value.backup_event_sequence
            or not anchors[0].sequence <= backup_head.sequence < created_sequence
            or len(transitions) == 2
            and transitions[1].sequence > backup_head.sequence
        ):
            raise CoreStorageUnavailable("Core history backup provenance is inconsistent.")
        return value.admission(event.id, event.sequence)

    def current(self, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        return self._inspect()

    @contextmanager
    def _receipt(self):
        self._connection.execute("SAVEPOINT core_history_receipt")
        try:
            yield
            self._connection.execute("RELEASE SAVEPOINT core_history_receipt")
        except BaseException:
            try:
                self._connection.execute("ROLLBACK TO SAVEPOINT core_history_receipt")
                self._connection.execute("RELEASE SAVEPOINT core_history_receipt")
            except BaseException as error:
                raise TransactionRollbackOutcomeUnknownError(
                    "Core history receipt rollback could not be confirmed."
                ) from error
            raise

    def _publish(self, value, *, receipt_id, kind, event_type, brane_type, relation_type):
        with self._receipt():
            created = self._events.append(
                event_type=BRANE_CREATED_EVENT_TYPE,
                source=BRANE_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload={"brane_id": receipt_id, "brane_type": brane_type},
            )
            self._branes.create_brane(
                brane_id=receipt_id, brane_type=brane_type, source_event_id=created.id
            )
            event = self._events.append(
                event_type=event_type,
                source=CORE_STORE_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=value.to_payload(),
            )
            self._relations.create_relation(
                relation_id=_relation_id(receipt_id),
                relation_type=relation_type,
                participants=_participants(value.identity, receipt_id),
                source_event_id=event.id,
            )
            self._connection.execute(
                "INSERT INTO core_storage_history_receipts "
                "(receipt_id, kind, source_event_id, payload_digest) VALUES (?, ?, ?, ?)",
                (receipt_id, kind, event.id, storage_payload_digest(value.to_payload())),
            )
            return self._inspect(value.identity.store_id)

    def enroll_anchor(self, enrollment, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(enrollment) is not CoreAnchorEnrollment:
            raise CoreStorageUnavailable("Core anchor enrollment is invalid.")
        current = self._inspect(enrollment.identity.store_id)
        if current.identity != enrollment.identity:
            raise CoreStorageUnavailable("Core anchor initialization differs.")
        if current.anchor_id is not None:
            if (current.anchor_id, current.anchor_digest) != (
                enrollment.anchor_id,
                enrollment.anchor_digest,
            ):
                raise CoreStorageUnavailable("Core anchor was already enrolled differently.")
            return current
        return self._publish(
            enrollment,
            receipt_id=enrollment.anchor_id,
            kind="anchor",
            event_type=CORE_ANCHOR_ENROLLED_EVENT,
            brane_type=CORE_ANCHOR_BRANE_TYPE,
            relation_type=CORE_ANCHOR_RELATION,
        )

    def publish(self, transition, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(transition) is not CoreHistoryTransition:
            raise CoreStorageUnavailable("Core restore transition is invalid.")
        current = self._inspect(transition.identity.store_id)
        prior = self._connection.execute(
            "SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, '$.restore_id') = ? "
            "ORDER BY sequence LIMIT 2",
            (CORE_HISTORY_TRANSITION_EVENT, transition.restore_id),
        ).fetchall()
        if prior:
            if (
                len(prior) != 1
                or _parse(event_from_row(prior[0]), CoreHistoryTransition) != transition
            ):
                raise CoreStorageUnavailable("Restore intent has conflicting canonical receipts.")
            if current != transition.admission(prior[0]["id"], prior[0]["sequence"]):
                raise CoreStorageUnavailable("Restore intent is no longer the current history.")
            return current
        if (
            current.identity != transition.identity
            or current.history_id != transition.backup_history_id
            or (current.anchor_id, current.anchor_digest)
            != (transition.anchor_id, transition.anchor_digest)
        ):
            raise CoreStorageUnavailable(
                "Restore transition differs from its exact backup history."
            )
        return self._publish(
            transition,
            receipt_id=transition.history_id,
            kind="history",
            event_type=CORE_HISTORY_TRANSITION_EVENT,
            brane_type=CORE_HISTORY_BRANE_TYPE,
            relation_type=CORE_HISTORY_RELATION,
        )
