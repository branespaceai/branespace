"""Canonical initial/restore history in native caller-owned SQLServer transactions."""

from uuid import UUID, uuid5

from branespace.data_layer.sqlserver.database.migrations import manifest_digest
from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.data_layer.sqlserver.runtime.identity import inspect_core_identity
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore, _event
from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
from branespace.data_layer.transactions.admission import require_physical_schema
from branespace.data_layer.transactions.admission_rows import decode_current_admission_rows
from branespace.data_layer.transactions.phase import observed_current_history
from branespace.data_layer.transactions.schema_current import COLUMNS as SCHEMA_COLUMNS
from branespace.data_layer.transactions.schema_current import compiled_manifest, installed_schema
from branespace.kernel.domain.extensions.preparation_changes import preparation_event_filter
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
    CORE_STORE_INITIALIZED_EVENT,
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
        if (history := observed_current_history(self, scope=scope)) is not None:
            return history
        if scope is not None:
            self._transactions.require_active_for_connection(scope, connection=self._connection)

        def read():
            return inspect_current_history(
                self._connection, self._transactions, expected_store_id=self._expected_store_id
            )

        observations = getattr(self._transactions, "observations", None)
        if (
            observations is not None
            and type(self) is SQLServerHistoryReader
            and self._transactions._connection is self._connection
        ):
            return observations.read((SQLServerHistoryReader, self._expected_store_id), read)
        return read()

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
                "SELECT (SELECT COUNT(*) FROM (SELECT TOP (2) 1 AS present FROM core_storage_history_receipts WHERE "
                "kind='anchor') a) AS anchor_count, CASE WHEN EXISTS (SELECT 1 FROM "
                "core_storage_history_receipts) THEN 1 ELSE 0 END AS has_receipts "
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
        if type(value) is CoreHistoryTransition and value.recovery is not None:
            from branespace.data_layer.transactions.schema_maintenance import complete

            complete(
                self._connection,
                dialect="sqlserver",
                identity=value.identity,
                source_event_id=event.id,
                transactions=self._transactions,
                scope=self._transactions._scope,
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


# The CTE contains scalar keys only. Canonical payload text is joined afterward,
# so Oracle never unions/sorts CLOBs and duplicate JSON keys remain detectable.
_CURRENT_ADMISSION_CTES = """storage_headers AS (SELECT TOP (2) * FROM core_storage_identity),
storage_initializations AS (SELECT TOP (2) id FROM events WHERE event_type=%(storage_initialization_kind)s),
storage_anchors AS (SELECT TOP (2) id,sequence FROM events WHERE event_type=%(storage_anchor_kind)s ORDER BY
    sequence DESC),
storage_transitions AS (SELECT TOP (2) id,sequence FROM events WHERE event_type=%(storage_history_kind)s ORDER BY
    sequence DESC),
storage_latest_transition AS (SELECT TOP (1) id FROM storage_transitions ORDER BY sequence DESC),
storage_provider_head AS (SELECT TOP (1) id FROM events WHERE storage_effective_admission=1 ORDER BY sequence
    DESC),
storage_event_head AS (SELECT TOP (1) id FROM events ORDER BY sequence DESC),
storage_anchor_participants AS (SELECT TOP (3) relation_id,position FROM relation_participants WHERE
    relation_id=%(storage_anchor_relation_id)s ORDER BY position),
storage_anchor_touching AS (SELECT TOP (2) storage_r.id FROM relations storage_r WHERE
    storage_r.relation_type=%(storage_anchor_relation_type)s AND EXISTS
    (SELECT 1 FROM relation_participants storage_p WHERE storage_p.relation_id=storage_r.id AND
    storage_p.target_type='brane' AND
    storage_p.target_id=%(storage_anchor_id)s)),
storage_history_participants AS (SELECT TOP (3) relation_id,position FROM relation_participants WHERE
    relation_id=%(storage_history_relation_id)s ORDER BY position),
storage_history_touching AS (SELECT TOP (2) storage_r.id FROM relations storage_r WHERE
    storage_r.relation_type=%(storage_history_relation_type)s AND
    EXISTS (SELECT 1 FROM relation_participants storage_p WHERE storage_p.relation_id=storage_r.id AND
    storage_p.target_type='brane' AND
    storage_p.target_id=%(storage_history_id)s))"""
_CURRENT_ADMISSION_KEYS = """SELECT 'storage_identity' AS record_role, CAST(store_id AS nvarchar(512)) AS
    record_key, 0 AS record_position FROM
    storage_headers
UNION ALL
SELECT 'storage_initialization' AS record_role, CAST(id AS nvarchar(512)) AS record_key, 0 AS record_position FROM
    storage_initializations
UNION ALL
SELECT 'storage_anchor' AS record_role, CAST(id AS nvarchar(512)) AS record_key, 0 AS record_position FROM
    storage_anchors
UNION ALL
SELECT 'storage_transition' AS record_role, CAST(id AS nvarchar(512)) AS record_key, 0 AS record_position FROM
    storage_transitions
UNION ALL
SELECT 'storage_provider' AS record_role, CAST(id AS nvarchar(512)) AS record_key, 0 AS record_position FROM
    storage_provider_head
UNION ALL
SELECT 'storage_head' AS record_role, CAST(id AS nvarchar(512)) AS record_key, 0 AS record_position FROM
    storage_event_head
UNION ALL
SELECT 'storage_cursor' AS record_role, CAST(id AS nvarchar(512)) AS record_key, 0 AS record_position FROM events
    WHERE
    sequence=%(storage_cursor_sequence)s
UNION ALL
SELECT 'storage_store_brane' AS record_role, CAST(store_id AS nvarchar(512)) AS record_key, 0 AS record_position
    FROM storage_headers
UNION ALL
SELECT 'storage_store_creation' AS record_role, CAST(storage_b.source_event_id AS nvarchar(512)) AS record_key, 0
    AS record_position FROM
    storage_headers storage_h JOIN branes storage_b ON storage_b.id=storage_h.store_id
UNION ALL
SELECT 'storage_schema_current' AS record_role, CAST('1' AS nvarchar(512)) AS record_key,
    0 AS record_position FROM core_schema_current WHERE singleton=1
UNION ALL
SELECT 'storage_migration' AS record_role, CAST(terminal_version AS nvarchar(512)) AS record_key,
    0 AS record_position FROM core_schema_current WHERE singleton=1
UNION ALL
SELECT 'storage_backup' AS record_role, CAST(JSON_VALUE(storage_e.payload_json,'$.backup_event_id') AS
    nvarchar(512)) AS record_key, 0
    AS record_position FROM storage_latest_transition t JOIN events storage_e ON storage_e.id=t.id
UNION ALL
SELECT 'storage_anchor_receipt' AS record_role, CAST(%(storage_anchor_id)s AS nvarchar(512)) AS record_key, 0 AS
    record_position WHERE
    %(storage_anchor_id)s IS NOT NULL
UNION ALL
SELECT 'storage_anchor_brane' AS record_role, CAST(%(storage_anchor_id)s AS nvarchar(512)) AS record_key, 0 AS
    record_position WHERE
    %(storage_anchor_id)s IS NOT NULL
UNION ALL
SELECT 'storage_anchor_creation' AS record_role, CAST(source_event_id AS nvarchar(512)) AS record_key, 0 AS
    record_position FROM
    branes WHERE id=%(storage_anchor_id)s
UNION ALL
SELECT 'storage_anchor_relation' AS record_role, CAST(%(storage_anchor_relation_id)s AS nvarchar(512)) AS
    record_key, 0 AS record_position
    WHERE %(storage_anchor_id)s IS NOT NULL
UNION ALL
SELECT 'storage_anchor_participant' AS record_role, CAST(relation_id AS nvarchar(512)) AS record_key, position AS
    record_position
    FROM storage_anchor_participants
UNION ALL
SELECT 'storage_anchor_count' AS record_role, CAST(%(storage_anchor_id)s AS nvarchar(512)) AS record_key, (SELECT
    COUNT(*) FROM
    storage_anchor_touching) AS record_position WHERE %(storage_anchor_id)s IS NOT NULL
UNION ALL
SELECT 'storage_history_receipt' AS record_role, CAST(%(storage_history_id)s AS nvarchar(512)) AS record_key, 0 AS
    record_position WHERE
    %(storage_history_id)s IS NOT NULL
UNION ALL
SELECT 'storage_history_brane' AS record_role, CAST(%(storage_history_id)s AS nvarchar(512)) AS record_key, 0 AS
    record_position WHERE
    %(storage_history_id)s IS NOT NULL
UNION ALL
SELECT 'storage_history_creation' AS record_role, CAST(source_event_id AS nvarchar(512)) AS record_key, 0 AS
    record_position FROM
    branes WHERE id=%(storage_history_id)s
UNION ALL
SELECT 'storage_history_relation' AS record_role, CAST(%(storage_history_relation_id)s AS nvarchar(512)) AS
    record_key, 0 AS
    record_position WHERE %(storage_history_id)s IS NOT NULL
UNION ALL
SELECT 'storage_history_participant' AS record_role, CAST(relation_id AS nvarchar(512)) AS record_key, position AS
    record_position
    FROM storage_history_participants
UNION ALL
SELECT 'storage_history_count' AS record_role, CAST(%(storage_history_id)s AS nvarchar(512)) AS record_key, (SELECT
    COUNT(*) FROM
    storage_history_touching) AS record_position WHERE %(storage_history_id)s IS NOT NULL
UNION ALL
SELECT 'storage_runtime_changed' AS record_role, CAST('' AS nvarchar(512)) AS record_key, CASE WHEN EXISTS (SELECT
    1 FROM events
    WHERE sequence>%(storage_cursor_sequence)s AND (event_type IN ({runtime_types}) OR source IN
    ({runtime_sources}))) THEN
    1 ELSE 0 END AS record_position"""
_CURRENT_ADMISSION_COLUMNS = tuple(
    f"storage_sc.{name} AS storage_sc_{name}" for name in SCHEMA_COLUMNS
) + (
    "storage_e.sequence AS storage_e_sequence",
    "storage_e.id AS storage_e_id",
    "storage_e.event_type AS storage_e_event_type",
    "storage_e.actor_id AS storage_e_actor_id",
    "storage_e.source AS storage_e_source",
    "storage_e.payload_json AS storage_e_payload_json",
    "storage_e.created_at AS storage_e_created_at",
    "storage_h.singleton AS storage_h_singleton",
    "storage_h.store_id AS storage_h_store_id",
    "storage_h.history_id AS storage_h_history_id",
    "storage_h.initialization_id AS storage_h_initialization_id",
    "storage_h.bootstrap_digest AS storage_h_bootstrap_digest",
    "storage_h.source_event_id AS storage_h_source_event_id",
    "storage_b.id AS storage_b_id",
    "storage_b.brane_type AS storage_b_brane_type",
    "storage_b.source_event_id AS storage_b_source_event_id",
    "storage_b.created_at AS storage_b_created_at",
    "storage_r.id AS storage_r_id",
    "storage_r.relation_type AS storage_r_relation_type",
    "storage_r.source_event_id AS storage_r_source_event_id",
    "storage_r.created_at AS storage_r_created_at",
    "storage_r.weight AS storage_r_weight",
    "storage_r.schema_version AS storage_r_schema_version",
    "storage_p.role AS storage_p_role",
    "storage_p.target_type AS storage_p_target_type",
    "storage_p.target_id AS storage_p_target_id",
    "storage_p.position AS storage_p_position",
    "storage_m.version AS storage_m_version",
    "storage_m.name AS storage_m_name",
    "storage_m.checksum AS storage_m_checksum",
    "storage_m.outcome AS storage_m_outcome",
    "storage_receipt.receipt_id AS storage_receipt_receipt_id",
    "storage_receipt.kind AS storage_receipt_kind",
    "storage_receipt.source_event_id AS storage_receipt_source_event_id",
    "storage_receipt.payload_digest AS storage_receipt_payload_digest",
)
_CURRENT_ADMISSION_JOINS = """LEFT JOIN events storage_e ON k.record_role IN
('storage_initialization','storage_anchor','storage_transition','storage_provider','storage_head','storage_cursor','storage_backup','storage_store_creation','storage_anchor_creation','storage_history_creation')
    AND storage_e.id=k.record_key
LEFT JOIN storage_headers storage_h ON k.record_role='storage_identity' AND storage_h.store_id=k.record_key
LEFT JOIN branes storage_b ON k.record_role IN
    ('storage_store_brane','storage_anchor_brane','storage_history_brane') AND storage_b.id=k.record_key
LEFT JOIN relations storage_r ON k.record_role IN ('storage_anchor_relation','storage_history_relation') AND
    storage_r.id=k.record_key
LEFT JOIN relation_participants storage_p ON k.record_role IN
    ('storage_anchor_participant','storage_history_participant') AND
    storage_p.relation_id=k.record_key AND storage_p.position=k.record_position
LEFT JOIN core_schema_current storage_sc ON k.record_role='storage_schema_current' AND storage_sc.singleton=1
LEFT JOIN core_schema_migrations storage_m ON k.record_role='storage_migration' AND storage_m.version=k.record_key
LEFT JOIN core_storage_history_receipts storage_receipt ON k.record_role IN
    ('storage_anchor_receipt','storage_history_receipt') AND
    storage_receipt.receipt_id=k.record_key"""


def current_admission_query_parts(*, expected_history=None, cursor=None):
    """Explicit native fragments for one caller-owned composite acquisition.

    Key rows use record_role/key/position; every private role, CTE, binding and
    result field has a storage_ prefix. Outer joins consume the common alias k.
    No SQL executes and no observation or authority is retained.
    """
    anchor_id = None if expected_history is None else expected_history.anchor_id
    history_id = (
        None
        if expected_history is None or expected_history.transition_event_id is None
        else expected_history.history_id
    )
    parameters = {
        "storage_initialization_kind": CORE_STORE_INITIALIZED_EVENT,
        "storage_anchor_kind": CORE_ANCHOR_ENROLLED_EVENT,
        "storage_history_kind": CORE_HISTORY_TRANSITION_EVENT,
        "storage_anchor_id": anchor_id,
        "storage_history_id": history_id,
        "storage_anchor_relation_type": CORE_ANCHOR_RELATION,
        "storage_history_relation_type": CORE_HISTORY_RELATION,
        "storage_anchor_relation_id": None if anchor_id is None else _relation_id(anchor_id),
        "storage_history_relation_id": None if history_id is None else _relation_id(history_id),
        "storage_cursor_sequence": None if cursor is None else cursor.sequence,
    }
    runtime_types, runtime_sources = preparation_event_filter(True)
    clauses = {}
    for category, values in (
        ("runtime_types", runtime_types),
        ("runtime_sources", runtime_sources),
    ):
        names = tuple(f"storage_{category}_{index}" for index in range(len(values)))
        parameters.update(zip(names, values, strict=True))
        clauses[category] = ",".join("%(" + name + ")s" for name in names)
    return (
        (_CURRENT_ADMISSION_CTES,),
        (_CURRENT_ADMISSION_KEYS.format(**clauses),),
        _CURRENT_ADMISSION_COLUMNS,
        (_CURRENT_ADMISSION_JOINS,),
        parameters,
    )


def decode_current_admission_records(
    records,
    *,
    expected_store_id=None,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    cursor=None,
    migrations,
    admission_migration_digest=None,
    schema_manifest=None,
):
    """Validate supplied storage rows only; no SQL, history replay or authority."""
    return decode_current_admission_rows(
        records,
        decode_event=_event,
        migrations=migrations,
        migration_digest=admission_migration_digest
        or (schema_manifest.digest if schema_manifest is not None else manifest_digest(migrations)),
        schema_manifest=schema_manifest,
        expected_store_id=expected_store_id,
        expected_identity=expected_identity,
        expected_revision=expected_revision,
        expected_history=expected_history,
        cursor=cursor,
    )


def read_current_admission(
    connection,
    transactions,
    *,
    expected_store_id=None,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    cursor=None,
    migrations=None,
    admission_migration_digest=None,
):
    """Acquire exact current witnesses in the caller's already-owned snapshot."""
    transactions.require_readable(connection)
    return _read_current_admission(
        connection,
        expected_store_id=expected_store_id,
        expected_identity=expected_identity,
        expected_revision=expected_revision,
        expected_history=expected_history,
        cursor=cursor,
        migrations=migrations,
        admission_migration_digest=admission_migration_digest,
    )


def _read_current_admission(
    connection,
    *,
    expected_store_id=None,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    cursor=None,
    migrations=None,
    admission_migration_digest=None,
):
    """Fixed SQL and decoding; its caller exclusively owns the native snapshot."""
    if migrations is None:
        migrations, schema_manifest = installed_schema("sqlserver")
    else:
        schema_manifest = compiled_manifest(migrations)
    ctes, keys, columns, joins, parameters = current_admission_query_parts(
        expected_history=expected_history,
        cursor=cursor,
    )
    statement = (
        "WITH "
        + ",\n".join((*ctes, "storage_keys AS (" + " UNION ALL ".join(keys) + ")"))
        + "\nSELECT k.record_role,k.record_key,k.record_position,"
        + ",".join(columns)
        + " FROM storage_keys k\n"
        + "\n".join(joins)
    )
    observation = decode_current_admission_records(
        rows(connection, statement, parameters),
        expected_store_id=expected_store_id,
        expected_identity=expected_identity,
        expected_revision=expected_revision,
        expected_history=expected_history,
        cursor=cursor,
        migrations=migrations,
        admission_migration_digest=admission_migration_digest,
        schema_manifest=schema_manifest,
    )
    require_physical_schema(connection, observation)
    return observation
