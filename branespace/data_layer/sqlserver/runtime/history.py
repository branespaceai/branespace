"""Canonical initial/restore history in native caller-owned SQLServer transactions."""

from uuid import UUID, uuid5

from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.data_layer.sqlserver.runtime.identity import inspect_core_identity
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore, _event
from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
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


class SQLServerHistoryReader:
    """No mutator is exposed on the ordinary conversation session participant."""

    def __init__(self, connection, transactions, *, expected_store_id=None):
        self._connection, self._transactions = connection, transactions
        self._expected_store_id = expected_store_id

    def current(self, *, scope=None):
        if scope is not None:
            self._transactions.require_active_for_connection(scope, connection=self._connection)
        return inspect_current_history(
            self._connection, self._transactions, expected_store_id=self._expected_store_id
        )

    def require_fact_history(self, history_id, event_sequence, *, scope=None, last_sequence=None):
        end = event_sequence if last_sequence is None else last_sequence
        if (
            type(event_sequence) is not int
            or type(end) is not int
            or not 1 <= event_sequence <= end < 2**63
        ):
            raise CoreStorageUnavailable("Historical fact interval is invalid.")
        if scope is not None:
            self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._transactions.coherent_read():
            current = self.current(scope=scope)
            count = row(
                self._connection,
                "SELECT COUNT(*) AS total FROM events WHERE sequence IN (%(first_sequence)s, %(last_sequence)s)",
                {"first_sequence": event_sequence, "last_sequence": end},
            )["total"]
            if count != len({event_sequence, end}):
                raise CoreStorageUnavailable("Historical fact is unavailable.")
            if current.transition_sequence is None or event_sequence >= current.transition_sequence:
                historical = current
            else:
                historical = SQLServerHistoryStore(self._connection, self._transactions)._inspect(
                    self._expected_store_id, at_sequence=event_sequence
                )
            if (
                history_id != historical.history_id
                or row(
                    self._connection,
                    (
                        "SELECT TOP (1) 1 FROM events WHERE event_type=%(kind)s AND "
                        "sequence>%(start_seq)s AND sequence<=%(end_seq)s "
                    ),
                    {
                        "kind": CORE_HISTORY_TRANSITION_EVENT,
                        "start_seq": event_sequence,
                        "end_seq": end,
                    },
                )
                is not None
            ):
                raise CoreStorageUnavailable("Historical fact belongs to another history.")

    def require_current(self, expected_history, *, scope=None):
        current = self.current(scope=scope)
        _require_history_admission(current, expected_history)
        return current


def _require_history_admission(current, expected_history):
    if expected_history is None:
        if current.anchor_id is not None:
            raise CoreStorageUnavailable("Enrolled storage requires exact history admission.")
    elif type(expected_history) is not CoreHistoryAdmission or current != expected_history:
        raise CoreStorageUnavailable("Core history differs from its admitted history.")


def inspect_current_history(
    connection, transactions, *, expected_store_id=None, expected_history=None
):
    """Inspection grants no admission and never renews an existing history pin."""
    with transactions.coherent_read():
        result = SQLServerHistoryStore(connection, transactions)._inspect(expected_store_id)
        if expected_history is not None and result != expected_history:
            raise CoreStorageUnavailable("Core history differs from its admitted history.")
        return result


class SQLServerHistoryStore:
    """Operator persistence; caller owns the transaction, exclusion and external anchor."""

    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions
        self._events = SQLServerEventStore(connection, transactions)
        self._branes = SQLServerBraneStore(connection, transactions)
        self._relations = SQLServerRelationStore(connection, transactions)

    def _heads(self, at_sequence):
        cutoff = (2**63 - 1) if at_sequence is None else at_sequence
        facts = row(
            self._connection,
            (
                "SELECT (SELECT COUNT(*) FROM core_storage_history_receipts WHERE "
                "kind='anchor') AS anchor_count, (SELECT COUNT(*) FROM "
                "core_storage_history_receipts) AS has_receipts "
            ),
        )
        latest = row(
            self._connection,
            (
                "SELECT r.source_event_id FROM core_storage_history_receipts r JOIN events e "
                "ON e.id=r.source_event_id WHERE r.kind='history' AND e.sequence<=%(cutoff)s "
                "ORDER BY e.sequence DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
            ),
            {"cutoff": cutoff},
        )
        return {
            **facts,
            "latest_projection": None if latest is None else latest["source_event_id"],
            "anchors": rows(
                self._connection,
                (
                    "SELECT * FROM events WHERE event_type=%(kind)s ORDER BY sequence DESC "
                    "OFFSET 0 ROWS FETCH NEXT 2 ROWS ONLY"
                ),
                {"kind": CORE_ANCHOR_ENROLLED_EVENT},
            ),
            "transitions": rows(
                self._connection,
                (
                    "SELECT * FROM events WHERE event_type=%(kind)s AND sequence<=%(cutoff)s "
                    "ORDER BY sequence DESC OFFSET 0 ROWS FETCH NEXT 2 ROWS ONLY"
                ),
                {"kind": CORE_HISTORY_TRANSITION_EVENT, "cutoff": cutoff},
            ),
        }

    def _projection(self, event, value, receipt_id, kind, brane_type, relation_type):
        projection = row(
            self._connection,
            "SELECT * FROM core_storage_history_receipts WHERE receipt_id=%(receipt_id)s",
            {"receipt_id": receipt_id},
        )
        if projection != {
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
        heads = self._heads(at_sequence)
        identity = inspect_core_identity(
            self._connection, self._transactions, expected_store_id=expected_store_id
        )
        anchors = tuple(_event(row) for row in heads["anchors"])
        indexed = heads["anchor_count"]
        transitions = tuple(_event(row) for row in heads["transitions"])
        if not anchors:
            if indexed or transitions or heads["has_receipts"]:
                raise CoreStorageUnavailable("Core anchor canonical receipt is unavailable.")
            return CoreHistoryAdmission(identity, identity.history_id)
        if len(anchors) != 1 or indexed != 1:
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
            if heads["latest_projection"] is not None:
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
        indexed_latest = heads["latest_projection"]
        previous_history = (
            identity.history_id
            if len(transitions) == 1
            else _parse(transitions[1], CoreHistoryTransition).history_id
        )
        backup_head = self._events.get_event(value.backup_event_id)
        if (
            indexed_latest is None
            or indexed_latest != event.id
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

    def _publish(self, value, *, receipt_id, kind, event_type, brane_type, relation_type):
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
        execute(
            self._connection,
            (
                "INSERT INTO core_storage_history_receipts (receipt_id, kind, source_event_id, "
                "payload_digest) VALUES (%(receipt_id)s, %(kind)s, %(source_event_id)s, "
                "%(payload_digest)s)"
            ),
            {
                "receipt_id": receipt_id,
                "kind": kind,
                "source_event_id": event.id,
                "payload_digest": storage_payload_digest(value.to_payload()),
            },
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
        with self._transactions.savepoint():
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
        prior = rows(
            self._connection,
            (
                "SELECT * FROM events WHERE event_type=%(kind)s AND ((CASE "
                "[__core__].core_json_type(payload_json,N'$',N'restore_id') WHEN 0 THEN 'null' "
                "WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN "
                "'array' WHEN 5 THEN 'object' END)='string' AND "
                "CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'restor"
                "e_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(re"
                "store_id)s)) ORDER BY sequence OFFSET 0 ROWS FETCH NEXT 2 ROWS ONLY"
            ),
            {"kind": CORE_HISTORY_TRANSITION_EVENT, "restore_id": transition.restore_id},
        )
        if prior:
            if len(prior) != 1 or _parse(_event(prior[0]), CoreHistoryTransition) != transition:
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
        with self._transactions.savepoint():
            return self._publish(
                transition,
                receipt_id=transition.history_id,
                kind="history",
                event_type=CORE_HISTORY_TRANSITION_EVENT,
                brane_type=CORE_HISTORY_BRANE_TYPE,
                relation_type=CORE_HISTORY_RELATION,
            )
