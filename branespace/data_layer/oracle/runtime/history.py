"""Canonical initial/restore history in native caller-owned Oracle transactions."""

from uuid import UUID, uuid5

from branespace.data_layer.oracle.database.migrations import manifest_digest
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.runtime.identity import inspect_core_identity
from branespace.data_layer.oracle.substrate.branes import OracleBraneStore
from branespace.data_layer.oracle.substrate.events import OracleEventStore, _event
from branespace.data_layer.oracle.substrate.relations import OracleRelationStore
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


class OracleHistoryReader:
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
            and type(self) is OracleHistoryReader
            and self._transactions._connection is self._connection
        ):
            return observations.read((OracleHistoryReader, self._expected_store_id), read)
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
                "SELECT COUNT(*) AS total FROM events WHERE sequence IN (:first_sequence, :last_sequence)",
                {"first_sequence": event_sequence, "last_sequence": end},
            )["total"]
            if count != len({event_sequence, end}):
                raise CoreStorageUnavailable("Historical fact is unavailable.")
            if current.transition_sequence is None or event_sequence >= current.transition_sequence:
                historical = current
            else:
                historical = OracleHistoryStore(self._connection, self._transactions)._inspect(
                    self._expected_store_id, at_sequence=event_sequence
                )
            if (
                history_id != historical.history_id
                or row(
                    self._connection,
                    "SELECT 1 FROM events WHERE event_type=:kind AND sequence>:start_seq "
                    "AND sequence<=:end_seq FETCH FIRST 1 ROW ONLY",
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
        result = OracleHistoryStore(connection, transactions)._inspect(expected_store_id)
        if expected_history is not None and result != expected_history:
            raise CoreStorageUnavailable("Core history differs from its admitted history.")
        return result


class OracleHistoryStore:
    """Operator persistence; caller owns the transaction, exclusion and external anchor."""

    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions
        self._events = OracleEventStore(connection, transactions)
        self._branes = OracleBraneStore(connection, transactions)
        self._relations = OracleRelationStore(connection, transactions)

    def _heads(self, at_sequence):
        cutoff = (2**63 - 1) if at_sequence is None else at_sequence
        facts = row(
            self._connection,
            "SELECT (SELECT COUNT(*) FROM core_storage_history_receipts WHERE kind='anchor') "
            "AS anchor_count, (SELECT COUNT(*) FROM core_storage_history_receipts) AS has_receipts FROM dual",
        )
        latest = row(
            self._connection,
            "SELECT r.source_event_id FROM core_storage_history_receipts r "
            "JOIN events e ON e.id=r.source_event_id WHERE r.kind='history' "
            "AND e.sequence<=:cutoff ORDER BY e.sequence DESC FETCH FIRST 1 ROW ONLY",
            {"cutoff": cutoff},
        )
        return {
            **facts,
            "latest_projection": None if latest is None else latest["source_event_id"],
            "anchors": rows(
                self._connection,
                "SELECT * FROM events WHERE event_type=:kind ORDER BY sequence DESC FETCH FIRST 2 ROWS ONLY",
                {"kind": CORE_ANCHOR_ENROLLED_EVENT},
            ),
            "transitions": rows(
                self._connection,
                "SELECT * FROM events WHERE event_type=:kind AND sequence<=:cutoff "
                "ORDER BY sequence DESC FETCH FIRST 2 ROWS ONLY",
                {"kind": CORE_HISTORY_TRANSITION_EVENT, "cutoff": cutoff},
            ),
        }

    def _projection(self, event, value, receipt_id, kind, brane_type, relation_type):
        projection = row(
            self._connection,
            "SELECT * FROM core_storage_history_receipts WHERE receipt_id=:receipt_id",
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
            "INSERT INTO core_storage_history_receipts "
            "(receipt_id, kind, source_event_id, payload_digest) "
            "VALUES (:receipt_id, :kind, :source_event_id, :payload_digest)",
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
                dialect="oracle",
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
            "SELECT * FROM events WHERE event_type=:kind AND JSON_EXISTS(payload_json, "
            '\'$?(@.restore_id.type() == "string" && @.restore_id == $value)\' PASSING :restore_id AS "value") '
            "ORDER BY sequence FETCH FIRST 2 ROWS ONLY",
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
# The initialization proof must retain its indexed type/range probe even when a
# plan compiled on a new, tiny store is reused after unrelated history grows.
_CURRENT_ADMISSION_CTES = """storage_headers AS (SELECT * FROM core_storage_identity FETCH FIRST 2 ROWS ONLY),
storage_initializations AS (SELECT /*+ INDEX(e core_preparation_type_idx) */ e.id FROM events e
    WHERE e.event_type=:storage_initialization_kind ORDER BY e.sequence FETCH FIRST 2 ROWS ONLY),
storage_anchors AS (SELECT id,sequence FROM events WHERE event_type=:storage_anchor_kind ORDER BY sequence DESC
    FETCH FIRST 2 ROWS
    ONLY),
storage_transitions AS (SELECT id,sequence FROM events WHERE event_type=:storage_history_kind ORDER BY sequence
    DESC FETCH FIRST 2
    ROWS ONLY),
storage_latest_transition AS (SELECT id FROM storage_transitions ORDER BY sequence DESC FETCH FIRST 1 ROWS ONLY),
storage_provider_head AS (SELECT id FROM events WHERE storage_effective_admission=1 ORDER BY sequence DESC FETCH
    FIRST 1
    ROWS ONLY),
storage_event_head AS (SELECT id FROM events WHERE sequence=(SELECT MAX(sequence) FROM events)),
storage_anchor_participants AS (SELECT relation_id,position FROM relation_participants WHERE
    relation_id=:storage_anchor_relation_id ORDER BY position FETCH FIRST 3 ROWS ONLY),
storage_anchor_touching AS (SELECT storage_r.id FROM relations storage_r WHERE
    storage_r.relation_type=:storage_anchor_relation_type AND EXISTS (SELECT 1
    FROM relation_participants storage_p WHERE storage_p.relation_id=storage_r.id AND storage_p.target_type='brane'
    AND storage_p.target_id=:storage_anchor_id)
    FETCH FIRST 2 ROWS ONLY),
storage_history_participants AS (SELECT relation_id,position FROM relation_participants WHERE
    relation_id=:storage_history_relation_id ORDER BY position FETCH FIRST 3 ROWS ONLY),
storage_history_touching AS (SELECT storage_r.id FROM relations storage_r WHERE
    storage_r.relation_type=:storage_history_relation_type AND EXISTS (SELECT 1
    FROM relation_participants storage_p WHERE storage_p.relation_id=storage_r.id AND storage_p.target_type='brane'
    AND storage_p.target_id=:storage_history_id)
    FETCH FIRST 2 ROWS ONLY)"""
_CURRENT_ADMISSION_KEYS = """SELECT 'storage_identity' AS record_role, CAST(store_id AS VARCHAR2(512)) AS
    record_key, 0 AS record_position FROM
    storage_headers
UNION ALL
SELECT 'storage_initialization' AS record_role, CAST(id AS VARCHAR2(512)) AS record_key, 0 AS record_position FROM
    storage_initializations
UNION ALL
SELECT 'storage_anchor' AS record_role, CAST(id AS VARCHAR2(512)) AS record_key, 0 AS record_position FROM
    storage_anchors
UNION ALL
SELECT 'storage_transition' AS record_role, CAST(id AS VARCHAR2(512)) AS record_key, 0 AS record_position FROM
    storage_transitions
UNION ALL
SELECT 'storage_provider' AS record_role, CAST(id AS VARCHAR2(512)) AS record_key, 0 AS record_position FROM
    storage_provider_head
UNION ALL
SELECT 'storage_head' AS record_role, CAST(id AS VARCHAR2(512)) AS record_key, 0 AS record_position FROM
    storage_event_head
UNION ALL
SELECT 'storage_cursor' AS record_role, CAST(id AS VARCHAR2(512)) AS record_key, 0 AS record_position FROM events
    WHERE
    sequence=:storage_cursor_sequence
UNION ALL
SELECT 'storage_store_brane' AS record_role, CAST(store_id AS VARCHAR2(512)) AS record_key, 0 AS record_position
    FROM storage_headers
UNION ALL
SELECT 'storage_store_creation' AS record_role, CAST(storage_b.source_event_id AS VARCHAR2(512)) AS record_key, 0
    AS record_position FROM
    storage_headers storage_h JOIN branes storage_b ON storage_b.id=storage_h.store_id
UNION ALL
SELECT 'storage_schema_current' AS record_role, CAST('1' AS VARCHAR2(512)) AS record_key,
    0 AS record_position FROM core_schema_current WHERE singleton=1
UNION ALL
SELECT 'storage_migration' AS record_role, CAST(terminal_version AS VARCHAR2(512)) AS record_key,
    0 AS record_position FROM core_schema_current WHERE singleton=1
UNION ALL
SELECT 'storage_backup' AS record_role, CAST(JSON_VALUE(storage_e.payload_json,'$.backup_event_id' RETURNING
    VARCHAR2(512) NULL ON
    ERROR) AS VARCHAR2(512)) AS record_key, 0 AS record_position FROM storage_latest_transition t JOIN events
    storage_e ON storage_e.id=t.id
UNION ALL
SELECT 'storage_anchor_receipt' AS record_role, CAST(:storage_anchor_id AS VARCHAR2(512)) AS record_key, 0 AS
    record_position FROM dual
    WHERE :storage_anchor_id IS NOT NULL
UNION ALL
SELECT 'storage_anchor_brane' AS record_role, CAST(:storage_anchor_id AS VARCHAR2(512)) AS record_key, 0 AS
    record_position FROM dual WHERE
    :storage_anchor_id IS NOT NULL
UNION ALL
SELECT 'storage_anchor_creation' AS record_role, CAST(source_event_id AS VARCHAR2(512)) AS record_key, 0 AS
    record_position FROM
    branes WHERE id=:storage_anchor_id
UNION ALL
SELECT 'storage_anchor_relation' AS record_role, CAST(:storage_anchor_relation_id AS VARCHAR2(512)) AS record_key,
    0 AS record_position
    FROM dual WHERE :storage_anchor_id IS NOT NULL
UNION ALL
SELECT 'storage_anchor_participant' AS record_role, CAST(relation_id AS VARCHAR2(512)) AS record_key, position AS
    record_position
    FROM storage_anchor_participants
UNION ALL
SELECT 'storage_anchor_count' AS record_role, CAST(:storage_anchor_id AS VARCHAR2(512)) AS record_key, (SELECT
    COUNT(*) FROM
    storage_anchor_touching) AS record_position FROM dual WHERE :storage_anchor_id IS NOT NULL
UNION ALL
SELECT 'storage_history_receipt' AS record_role, CAST(:storage_history_id AS VARCHAR2(512)) AS record_key, 0 AS
    record_position FROM dual
    WHERE :storage_history_id IS NOT NULL
UNION ALL
SELECT 'storage_history_brane' AS record_role, CAST(:storage_history_id AS VARCHAR2(512)) AS record_key, 0 AS
    record_position FROM dual
    WHERE :storage_history_id IS NOT NULL
UNION ALL
SELECT 'storage_history_creation' AS record_role, CAST(source_event_id AS VARCHAR2(512)) AS record_key, 0 AS
    record_position FROM
    branes WHERE id=:storage_history_id
UNION ALL
SELECT 'storage_history_relation' AS record_role, CAST(:storage_history_relation_id AS VARCHAR2(512)) AS
    record_key, 0 AS record_position
    FROM dual WHERE :storage_history_id IS NOT NULL
UNION ALL
SELECT 'storage_history_participant' AS record_role, CAST(relation_id AS VARCHAR2(512)) AS record_key, position AS
    record_position
    FROM storage_history_participants
UNION ALL
SELECT 'storage_history_count' AS record_role, CAST(:storage_history_id AS VARCHAR2(512)) AS record_key, (SELECT
    COUNT(*) FROM
    storage_history_touching) AS record_position FROM dual WHERE :storage_history_id IS NOT NULL
UNION ALL
SELECT 'storage_runtime_changed' AS record_role, CAST('' AS VARCHAR2(512)) AS record_key, CASE WHEN EXISTS (SELECT
    1 FROM events
    WHERE sequence>:storage_cursor_sequence AND (event_type IN ({runtime_types}) OR source IN ({runtime_sources})))
    THEN 1
    ELSE 0 END AS record_position FROM dual"""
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
def _current_admission_locators(*, expected_history=None, cursor=None):
    """Finite native locator selectors and payload fields for staged admission."""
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
        clauses[category] = ",".join(":" + name for name in names)
    return (
        (_CURRENT_ADMISSION_CTES,),
        (_CURRENT_ADMISSION_KEYS.format(**clauses),),
        _CURRENT_ADMISSION_COLUMNS,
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
        migrations, schema_manifest = installed_schema("oracle")
    else:
        schema_manifest = compiled_manifest(migrations)
    return decode_current_admission_records(
        acquire_current_admission_records(
            read=lambda sql, parameters: rows(connection, sql, parameters),
            expected_history=expected_history,
            cursor=cursor,
        ),
        expected_store_id=expected_store_id,
        expected_identity=expected_identity,
        expected_revision=expected_revision,
        expected_history=expected_history,
        cursor=cursor,
        migrations=migrations,
        admission_migration_digest=admission_migration_digest,
        schema_manifest=schema_manifest,
    )


# Each family has one bounded unique-key lookup. A chain of six lateral joins
# exhausted Oracle PGA during the first parse even on an almost empty store.
# Materialize only the finite locators in Python, inside the caller's unchanged
# coherent snapshot, then acquire all native payload families in one set read.
_STORAGE_PAYLOAD_FAMILIES = (
    ("storage_e", "events", "id=k.record_key", (
        "storage_initialization", "storage_anchor", "storage_transition",
        "storage_provider", "storage_head", "storage_cursor", "storage_backup",
        "storage_store_creation", "storage_anchor_creation", "storage_history_creation",
    )),
    ("storage_h", "core_storage_identity", "store_id=k.record_key", ("storage_identity",)),
    ("storage_b", "branes", "id=k.record_key", (
        "storage_store_brane", "storage_anchor_brane", "storage_history_brane",
    )),
    ("storage_r", "relations", "id=k.record_key", (
        "storage_anchor_relation", "storage_history_relation",
    )),
    ("storage_p", "relation_participants", "relation_id=k.record_key AND position=k.record_position", (
        "storage_anchor_participant", "storage_history_participant",
    )),
    ("storage_sc", "core_schema_current", "singleton=1", ("storage_schema_current",)),
    ("storage_m", "core_schema_migrations", "version=k.record_key", ("storage_migration",)),
    ("storage_receipt", "core_storage_history_receipts", "receipt_id=k.record_key", (
        "storage_anchor_receipt", "storage_history_receipt",
    )),
    (None, None, None, ("storage_anchor_count", "storage_history_count", "storage_runtime_changed")),
)
_STORAGE_KEY_LIMIT = 64


def acquire_current_admission_records(*, read, expected_history=None, cursor=None):
    """Two bounded set reads in the caller's already-owned coherent snapshot.

    This selects adapter-owned SQL only. Locators retain duplicate evidence;
    nothing is published, cached, or decoded until both reads have completed.
    The payload statement has one independent PK plan per disjoint role family.
    """
    ctes, keys, columns, parameters = _current_admission_locators(
        expected_history=expected_history, cursor=cursor,
    )
    key_sql = (
        "WITH " + ",\n".join(ctes) + " SELECT * FROM ("
        + " UNION ALL ".join(keys) + f") FETCH FIRST {_STORAGE_KEY_LIMIT + 1} ROWS ONLY"
    )
    locators = tuple(read(key_sql, parameters))
    roles = {role for _, _, _, names in _STORAGE_PAYLOAD_FAMILIES for role in names}
    if not locators or len(locators) > _STORAGE_KEY_LIMIT:
        raise CoreStorageUnavailable("Oracle current storage locators exceed their bound.")
    bindings, selectors = {}, []
    for index, locator in enumerate(locators):
        if set(locator) != {"record_role", "record_key", "record_position"}:
            raise CoreStorageUnavailable("Oracle current storage locator is malformed.")
        role, key, position = (locator[name] for name in (
            "record_role", "record_key", "record_position",
        ))
        if (type(role) is not str or role not in roles
                or key is not None and (type(key) is not str or len(key.encode("utf-8")) > 512)
                or type(position) is not int or not -(2**63) <= position < 2**63):
            raise CoreStorageUnavailable("Oracle current storage locator is malformed.")
        names = tuple(f"storage_bound_{index}_{suffix}" for suffix in ("role", "key", "position"))
        bindings.update(zip(names, (role, key, position), strict=True))
        selectors.append(
            f"SELECT CAST(:{names[0]} AS VARCHAR2(64)) AS record_role,"
            f"CAST(:{names[1]} AS VARCHAR2(512)) AS record_key,"
            f"CAST(:{names[2]} AS NUMBER(19)) AS record_position FROM dual"
        )
    branches = []
    for alias, table, predicate, names in _STORAGE_PAYLOAD_FAMILIES:
        fields = []
        for column in columns:
            expression, _, name = column.rpartition(" AS ")
            fields.append((expression if expression.partition(".")[0] == alias else "NULL") + " AS " + name)
        branch = (
            "SELECT k.record_role,k.record_key,k.record_position," + ",".join(fields)
            + " FROM storage_bound_keys k "
        )
        if table is not None:
            branch += (
                "OUTER APPLY (SELECT * FROM " + table + " WHERE " + predicate
                + " FETCH FIRST 1 ROW ONLY) " + alias
            )
        branch += " WHERE k.record_role IN (" + ",".join("'" + name + "'" for name in names) + ")"
        branches.append(branch)
    payload_sql = (
        "WITH storage_bound_keys AS (" + " UNION ALL ".join(selectors) + ") SELECT * FROM ("
        + " UNION ALL ".join(branches) + f") FETCH FIRST {_STORAGE_KEY_LIMIT + 1} ROWS ONLY"
    )
    result = tuple(read(payload_sql, bindings))
    if len(result) != len(locators):
        raise CoreStorageUnavailable("Oracle current storage payload cardinality changed.")
    return result
