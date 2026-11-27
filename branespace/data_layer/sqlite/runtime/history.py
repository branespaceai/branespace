"""SQLite canonical history inspection and caller-owned operator receipts."""

import sqlite3
from contextlib import contextmanager, nullcontext
from uuid import UUID, uuid5

from branespace.data_layer.common.transactions.admission import require_physical_schema
from branespace.data_layer.common.transactions.phase import observed_current_history
from branespace.data_layer.common.transactions.schema_current import (
    COLUMNS as SCHEMA_COLUMNS,
)
from branespace.data_layer.common.transactions.schema_current import (
    installed_schema,
    require_schema_current,
)
from branespace.data_layer.sqlite.runtime.initialization import (
    _IDENTITY_OBSERVATION_COLUMNS,
    _identity_from_observation,
)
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
    CORE_STORE_INITIALIZED_EVENT,
    CoreAnchorEnrollment,
    CoreHistoryAdmission,
    CoreHistoryTransition,
    CoreStorageUnavailable,
    CoreStoreIdentity,
    storage_payload_digest,
)
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError


@contextmanager
def history_snapshot(connection, *, transactions=None):
    """Reuse a caller's snapshot/writer or acquire a coherent read snapshot."""
    with (
        nullcontext()
        if connection.in_transaction
        else sqlite_read_snapshot(connection, transactions=transactions)
    ):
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
        with history_snapshot(self._connection, transactions=self._transactions):
            yield

    def current(self, *, scope=None):
        if (history := observed_current_history(self, scope=scope)) is not None:
            return history
        with self._snapshot(scope):

            def read():
                return SQLiteHistoryStore(self._connection, self._transactions)._inspect()

            observations = getattr(self._transactions, "observations", None)
            if (
                observations is not None
                and type(self) is SQLiteHistoryReader
                and self._transactions._connection is self._connection
            ):
                return observations.read((SQLiteHistoryReader,), read)
            return read()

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
            from branespace.data_layer.common.transactions.admission_rows import history_interval

            crossed = history_interval(self._connection, event_sequence, last, dialect="sqlite")
            if current.transition_sequence is None or event_sequence >= current.transition_sequence:
                historical = current
            else:
                historical = SQLiteHistoryStore(self._connection, self._transactions)._inspect(
                    at_sequence=event_sequence
                )
            if crossed:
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

    def _heads(self, at_sequence, *, expected_store_id=None):
        cutoff = (2**63 - 1) if at_sequence is None else at_sequence
        # Resolve receipt event keys directly. Ordering an events/receipts join
        # can walk every unrelated event when the receipt set is empty or old.
        rows = self._connection.execute(
            "WITH identity_headers AS (SELECT * FROM core_bootstrap_receipt LIMIT 2), "
            "identity_initializations AS (SELECT * FROM events WHERE event_type = ? LIMIT 2), "
            "anchors AS (SELECT * FROM events WHERE event_type = ? "
            "ORDER BY sequence DESC LIMIT 2), "
            "transitions AS (SELECT * FROM events WHERE event_type = ? AND sequence <= ? "
            "ORDER BY sequence DESC LIMIT 2), "
            "heads AS (SELECT 'anchor' AS head_kind, * FROM anchors UNION ALL "
            "SELECT 'history' AS head_kind, * FROM transitions), "
            "projection AS (SELECT (SELECT COUNT(*) FROM (SELECT 1 FROM core_storage_history_receipts "
            "WHERE kind = 'anchor' LIMIT 2)) AS anchor_count, "
            "EXISTS(SELECT 1 FROM core_storage_history_receipts) AS has_receipts, "
            "(SELECT r.source_event_id FROM core_storage_history_receipts r "
            "WHERE r.kind = 'history' "
            "AND (SELECT sequence FROM events WHERE id = r.source_event_id) <= ? "
            "ORDER BY (SELECT sequence FROM events WHERE id = r.source_event_id) DESC "
            "LIMIT 1) AS latest_projection) "
            "SELECT h.*, p.*, "
            + _IDENTITY_OBSERVATION_COLUMNS
            + " FROM projection p LEFT JOIN identity_headers ih ON 1=1 "
            "LEFT JOIN identity_initializations ii ON 1=1 "
            "LEFT JOIN branes ib ON ib.id=ih.store_id "
            "LEFT JOIN events ic ON ic.id=ib.source_event_id "
            "LEFT JOIN heads h ON 1=1 "
            "ORDER BY h.sequence DESC",
            (
                CORE_STORE_INITIALIZED_EVENT,
                CORE_ANCHOR_ENROLLED_EVENT,
                CORE_HISTORY_TRANSITION_EVENT,
                cutoff,
                cutoff,
            ),
        ).fetchall()
        identity = _identity_from_observation(rows[0])
        if expected_store_id is not None and identity.store_id != expected_store_id:
            raise CoreStorageUnavailable("Core history belongs to another store.")
        return (
            tuple(event_from_row(row) for row in rows if row["head_kind"] == "anchor"),
            tuple(event_from_row(row) for row in rows if row["head_kind"] == "history"),
            {**dict(rows[0]), "identity": identity},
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
        anchors, transitions, projection = self._heads(
            at_sequence, expected_store_id=expected_store_id
        )
        identity = projection["identity"]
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
            if type(value) is CoreHistoryTransition and value.recovery is not None:
                from branespace.data_layer.common.transactions.schema_current.maintenance import (
                    complete,
                )

                complete(
                    self._connection,
                    dialect="sqlite",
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


def _admission_rows_query():
    """One bounded current join; scalar heads precede payload/graph acquisition."""
    event_columns = (
        "sequence",
        "id",
        "event_type",
        "actor_id",
        "source",
        "payload_json",
        "created_at",
    )
    from branespace.kernel.domain.extensions.preparation_changes import preparation_event_filter

    runtime_types, sources = preparation_event_filter(True)
    quoted_types = ",".join("'" + item + "'" for item in runtime_types)
    return f"""
        WITH initialization AS (
            SELECT id FROM events WHERE event_type='{CORE_STORE_INITIALIZED_EVENT}' LIMIT 2
        ), anchors AS (
            SELECT id FROM events WHERE event_type='{CORE_ANCHOR_ENROLLED_EVENT}'
            ORDER BY sequence DESC LIMIT 2
        ), histories AS (
            SELECT id FROM events WHERE event_type='{CORE_HISTORY_TRANSITION_EVENT}'
            ORDER BY sequence DESC LIMIT 2
        ), provider AS (
            SELECT id FROM events WHERE sequence=(
            SELECT MAX(sequence) FROM events INDEXED BY core_current_admission_idx
            WHERE event_type='kernel.storage.provider_admitted.v1'
               OR (event_type='kernel.storage.history_transitioned.v1'
                   AND json_type(payload_json, '$.recovery') IS NOT NULL)
            )
        ), event_head AS (SELECT id FROM events WHERE sequence=(SELECT MAX(sequence) FROM events)),
        roots(role, id) AS (
            SELECT 'header', NULL UNION ALL
            SELECT 'initialization', id FROM initialization UNION ALL
            SELECT 'anchor', id FROM anchors UNION ALL
            SELECT 'history', id FROM histories UNION ALL
            SELECT 'provider', id FROM provider UNION ALL
            SELECT 'head', id FROM event_head UNION ALL
            SELECT 'cursor', id FROM events WHERE sequence=:cursor_sequence
        ), graphs(role, receipt_id, relation_id, relation_type) AS (
            VALUES ('anchor', :anchor_id, :anchor_relation, :anchor_type),
                   ('history', :history_id, :history_relation, :history_type)
        )
        SELECT roots.role, e.*,
            h.singleton AS header_singleton, h.store_id AS header_store_id,
            h.history_id AS header_history_id, h.initialization_id AS header_initialization_id,
            h.bootstrap_digest AS header_bootstrap_digest, h.schema_checksum AS header_checksum,
            b.id AS brane_id, b.brane_type, b.source_event_id AS brane_source_event_id,
            b.created_at AS brane_created_at,
            {", ".join("c." + name + " AS creation_" + name for name in event_columns)},
            r.receipt_id, r.kind AS receipt_kind, r.source_event_id AS receipt_event_id,
            r.payload_digest AS receipt_digest,
            l.id AS relation_id, l.relation_type, l.source_event_id AS relation_event_id,
            l.created_at AS relation_created_at, l.weight AS relation_weight,
            l.schema_version AS relation_schema_version,
            p1.role AS first_role, p1.target_type AS first_type, p1.target_id AS first_id,
            p2.role AS second_role, p2.target_type AS second_type, p2.target_id AS second_id,
            (SELECT COUNT(*) FROM (SELECT 1 FROM relation_participants p
                WHERE p.relation_id=l.id LIMIT 3)) AS participant_count,
            (SELECT COUNT(*) FROM (SELECT 1 FROM relation_participants p JOIN relations x
                ON x.id=p.relation_id WHERE p.target_type='brane' AND p.target_id=g.receipt_id
                AND x.relation_type=g.relation_type LIMIT 2)) AS relation_count,
            {", ".join("backup." + name + " AS backup_" + name for name in event_columns)},
            {", ".join("sc." + name + " AS schema_" + name for name in SCHEMA_COLUMNS)},
            tm.version AS migration_version, tm.name AS migration_name,
            tm.checksum AS migration_checksum,
            EXISTS(SELECT 1 FROM core_storage_history_receipts) AS has_receipts,
            (SELECT COUNT(*) FROM (SELECT 1 FROM core_storage_history_receipts
                WHERE kind='anchor' LIMIT 2)) AS anchor_receipt_count,
            EXISTS(SELECT 1 FROM events WHERE sequence > :cursor_sequence
                AND (event_type IN ({quoted_types}) OR source='{sources[0]}') LIMIT 1)
                AS runtime_changed
        FROM roots CROSS JOIN core_bootstrap_receipt h
        LEFT JOIN core_schema_current sc ON roots.role='header' AND sc.singleton=1
        LEFT JOIN kernel_migrations tm ON tm.version=sc.terminal_version
        LEFT JOIN events e ON e.id=roots.id
        LEFT JOIN graphs g ON g.role=roots.role
        LEFT JOIN branes b ON b.id=CASE WHEN roots.role='initialization' THEN h.store_id
            ELSE g.receipt_id END
        LEFT JOIN events c ON c.id=b.source_event_id
        LEFT JOIN core_storage_history_receipts r ON r.receipt_id=g.receipt_id
        LEFT JOIN relations l ON l.id=g.relation_id
        LEFT JOIN relation_participants p1 ON p1.relation_id=l.id AND p1.position=1
        LEFT JOIN relation_participants p2 ON p2.relation_id=l.id AND p2.position=2
        LEFT JOIN events backup ON roots.role='history'
            AND backup.id=json_extract(e.payload_json, '$.backup_event_id')
        ORDER BY roots.role, e.sequence DESC
    """


def current_admission_query_parts(*, expected_history=None, cursor=None):
    """Bounded SQLite storage rows for the closed composed phase query.

    The nested statement unions scalar event keys before joining payloads. Its
    finite result is materialized once, then joined by role/id in the composite.
    """
    anchor_id = None if expected_history is None else expected_history.anchor_id
    history_id = (
        None
        if expected_history is None or expected_history.transition_event_id is None
        else expected_history.history_id
    )
    parameters = {
        "cursor_sequence": 0 if cursor is None else cursor.sequence,
        "anchor_id": anchor_id,
        "history_id": history_id,
        "anchor_relation": None if anchor_id is None else _relation_id(anchor_id),
        "history_relation": None if history_id is None else _relation_id(history_id),
        "anchor_type": CORE_ANCHOR_RELATION,
        "history_type": CORE_HISTORY_RELATION,
    }
    statement = _admission_rows_query()
    for name in parameters:
        statement = statement.replace(":" + name, ":storage_" + name)
    event_columns = (
        "sequence",
        "id",
        "event_type",
        "actor_id",
        "source",
        "payload_json",
        "created_at",
    )
    names = (
        "role",
        *event_columns,
        "header_singleton",
        "header_store_id",
        "header_history_id",
        "header_initialization_id",
        "header_bootstrap_digest",
        "header_checksum",
        "brane_id",
        "brane_type",
        "brane_source_event_id",
        "brane_created_at",
        *("creation_" + name for name in event_columns),
        "receipt_id",
        "receipt_kind",
        "receipt_event_id",
        "receipt_digest",
        "relation_id",
        "relation_type",
        "relation_event_id",
        "relation_created_at",
        "relation_weight",
        "relation_schema_version",
        "first_role",
        "first_type",
        "first_id",
        "second_role",
        "second_type",
        "second_id",
        "participant_count",
        "relation_count",
        *("backup_" + name for name in event_columns),
        *("schema_" + name for name in SCHEMA_COLUMNS),
        "migration_version",
        "migration_name",
        "migration_checksum",
        "has_receipts",
        "anchor_receipt_count",
        "runtime_changed",
    )
    return (
        ["storage_rows AS MATERIALIZED (" + statement + ")"],
        [
            "SELECT 'storage_'||role AS record_role,COALESCE(id,'1') AS record_key,"
            "NULL AS record_position FROM storage_rows"
        ],
        ["storage_row." + name + " AS storage_" + name for name in names],
        [
            "LEFT JOIN storage_rows storage_row ON k.record_role='storage_'||storage_row.role "
            "AND k.record_key=COALESCE(storage_row.id,'1') AND k.record_position IS NULL"
        ],
        {"storage_" + name: value for name, value in parameters.items()},
    )


def read_current_admission(
    connection,
    *,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    cursor=None,
    include_visit_heads=False,
):
    """One current acquisition; full chain verification remains startup/audit work."""
    if not connection.in_transaction:
        raise CoreStorageUnavailable("Current storage observation requires an owned snapshot.")
    return _read_current_admission(
        connection,
        expected_identity=expected_identity,
        expected_revision=expected_revision,
        expected_history=expected_history,
        cursor=cursor,
        include_visit_heads=include_visit_heads,
    )


_CURRENT_ADMISSION_READER = read_current_admission


def _read_current_admission(
    connection,
    *,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    cursor=None,
    include_visit_heads=False,
):
    """Fixed host readers also use this complete statement under private custody."""
    from branespace.data_layer.common.transactions.admission_rows import (
        include_visit_parts,
        with_visit_heads,
    )

    try:
        parts = current_admission_query_parts(expected_history=expected_history, cursor=cursor)
        ctes, keys, columns, joins, parameters = (
            include_visit_parts(parts, "sqlite", include_visit_heads)
            if include_visit_heads
            else parts
        )
        ctes = (*ctes, "storage_keys AS (" + " UNION ALL ".join(keys) + ")")
        statement = (
            "WITH "
            + ",\n".join(ctes)
            + " SELECT k.record_role,k.record_key,k.record_position,"
            + ",".join(columns)
            + " FROM storage_keys k "
            + " ".join(joins)
        )
        records = connection.execute(statement, parameters).fetchall()
        observation = decode_current_admission_records(
            records,
            expected_identity=expected_identity,
            expected_revision=expected_revision,
            expected_history=expected_history,
            cursor=cursor,
        )
        require_physical_schema(connection, observation)
        return (
            with_visit_heads(observation, records, include_visit_heads)
            if include_visit_heads
            else observation
        )
    except ValueError, TypeError, KeyError, AttributeError, sqlite3.Error:
        raise CoreStorageUnavailable(
            "Current storage admission is unavailable or changed."
        ) from None


def decode_current_admission_records(
    records,
    *,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    cursor=None,
    schema_manifest=None,
):
    """Validate supplied storage roles only; this decoder performs no database reads."""
    from branespace.data_layer.common.transactions.admission import (
        CurrentAdmissionEvidence,
        StorageReceiptEvidence,
        validate_current_admission,
    )
    from branespace.data_layer.sqlite.runtime.initialization import _HEADER_CHECKSUM
    from branespace.data_layer.sqlite.substrate.branes.store import brane_from_row
    from branespace.kernel.domain.substrate.branes import Relation

    try:
        rows = []
        roles = {"header", "initialization", "anchor", "history", "provider", "head", "cursor"}
        for record in records:
            record = dict(record)
            role = record["record_role"]
            if not role.startswith("storage_"):
                continue
            role = role.removeprefix("storage_")
            if role not in roles or record["record_position"] is not None:
                raise ValueError
            row = {
                name.removeprefix("storage_"): record[name]
                for name in record
                if name.startswith("storage_")
            }
            if row["role"] != role or record["record_key"] != (
                "1" if role == "header" else row["id"]
            ):
                raise ValueError
            rows.append(row)
        rows.sort(key=lambda row: (row["role"], -(row["sequence"] or 0)))
        grouped = {}
        for row in rows:
            grouped.setdefault(row["role"], []).append(row)
        if len(grouped.get("header", ())) != 1 or len(grouped.get("initialization", ())) != 1:
            raise ValueError
        header = grouped["header"][0]
        if header["header_singleton"] != 1 or header["header_checksum"] != _HEADER_CHECKSUM:
            raise ValueError
        identity = CoreStoreIdentity(
            *(
                header["header_" + name]
                for name in (
                    "store_id",
                    "history_id",
                    "initialization_id",
                    "bootstrap_digest",
                )
            )
        )
        columns = (
            "sequence",
            "id",
            "event_type",
            "actor_id",
            "source",
            "payload_json",
            "created_at",
        )

        def event(row, prefix=""):
            return (
                None
                if row[prefix + "id"] is None
                else event_from_row({name: row[prefix + name] for name in columns})
            )

        def brane(row):
            return (
                None
                if row["brane_id"] is None
                else brane_from_row(
                    {
                        "id": row["brane_id"],
                        "brane_type": row["brane_type"],
                        "source_event_id": row["brane_source_event_id"],
                        "created_at": row["brane_created_at"],
                    }
                )
            )

        def receipt(role):
            selected = grouped.get(role, ())
            if not selected:
                return None
            row = selected[0]
            relation = None
            if row["relation_id"] is not None:
                if row["participant_count"] != 2:
                    raise ValueError
                relation = Relation(
                    row["relation_id"],
                    row["relation_type"],
                    tuple(
                        RelationParticipant(
                            row[p + "role"], RelationTargetType(row[p + "type"]), row[p + "id"], i
                        )
                        for i, p in ((1, "first_"), (2, "second_"))
                    ),
                    row["relation_event_id"],
                    row["relation_created_at"],
                    row["relation_weight"],
                    row["relation_schema_version"],
                )
            return StorageReceiptEvidence(
                {
                    "receipt_id": row["receipt_id"],
                    "kind": row["receipt_kind"],
                    "source_event_id": row["receipt_event_id"],
                    "payload_digest": row["receipt_digest"],
                },
                brane(row),
                event(row, "creation_"),
                relation,
                row["relation_count"],
            )

        def single(role):
            selected = grouped.get(role, ())
            if len(selected) > 1:
                raise ValueError
            return None if not selected else event(selected[0])

        if (
            not grouped.get("anchor")
            and header["has_receipts"]
            or grouped.get("anchor")
            and header["anchor_receipt_count"] != 1
        ):
            raise ValueError
        initial = grouped["initialization"][0]
        if schema_manifest is None:
            schema_manifest = installed_schema("sqlite")[1]
        require_schema_current(
            {name: header["schema_" + name] for name in SCHEMA_COLUMNS},
            {
                **{name: header["migration_" + name] for name in ("version", "name", "checksum")},
                "outcome": "applied",
            },
            manifest=schema_manifest,
            identity=identity,
            initialization=event(initial),
            provider=single("provider"),
        )
        head = single("head")
        evidence = CurrentAdmissionEvidence(
            identity,
            event(initial),
            brane(initial),
            event(initial, "creation_"),
            tuple(event(row) for row in grouped.get("anchor", ())),
            tuple(event(row) for row in grouped.get("history", ())),
            receipt("anchor"),
            receipt("history"),
            None if not grouped.get("history") else event(grouped["history"][0], "backup_"),
            single("provider"),
            (head.sequence, head.id, head.event_type, head.source),
            single("cursor"),
            bool(header["runtime_changed"]),
        )
        return validate_current_admission(
            evidence,
            expected_identity=expected_identity,
            expected_revision=expected_revision,
            expected_history=expected_history,
            cursor=cursor,
            schema_revision=header["schema_revision"],
        )
    except ValueError, TypeError, KeyError, AttributeError:
        raise CoreStorageUnavailable(
            "Current storage admission is unavailable or changed."
        ) from None
