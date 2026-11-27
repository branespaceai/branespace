"""Canonical initial/restore history and exact caller-owned PostgreSQL receipts."""

from contextlib import contextmanager
from uuid import UUID, uuid5

from psycopg.pq import TransactionStatus

from branespace.data_layer.common.transactions.admission import (
    CurrentAdmissionEvidence,
    StorageReceiptEvidence,
    require_physical_schema,
    validate_current_admission,
)
from branespace.data_layer.common.transactions.phase import observed_current_history
from branespace.data_layer.common.transactions.schema_current import (
    compiled_manifest,
    installed_schema,
    require_schema_current,
)
from branespace.data_layer.postgresql.database.schema import (
    _IDENTITY_OBSERVATION_COLUMNS,
    _identity_from_observation,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.substrate.graph import (
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
    _brane,
    _relation,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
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


@contextmanager
def history_snapshot(connection):
    """Reuse the caller's snapshot/writer; otherwise own one coherent read snapshot."""
    status = connection.info.transaction_status
    if status == TransactionStatus.IDLE:
        with postgresql_read_snapshot(connection):
            yield
    elif status == TransactionStatus.INTRANS:
        yield
    else:
        raise CoreStorageUnavailable("Core history snapshot is unavailable.")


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


_CURRENT_ADMISSION_SQL = (
    "WITH storage_anchors AS (SELECT * FROM events WHERE event_type = %(storage_anchor_kind)s "
    "ORDER BY sequence DESC LIMIT 2), "
    "storage_transitions AS (SELECT * FROM events WHERE event_type = %(storage_history_kind)s "
    "ORDER BY sequence DESC LIMIT 2), "
    "storage_head AS (SELECT sequence,id,event_type,source FROM events "
    "ORDER BY sequence DESC LIMIT 1), "
    "storage_receipt_keys(kind, receipt_id, relation_type, relation_id) AS (VALUES "
    "('anchor', %(storage_anchor_id)s::text, %(storage_anchor_relation_type)s::text, "
    "%(storage_anchor_relation_id)s::text), "
    "('history', %(storage_history_id)s::text, %(storage_history_relation_type)s::text, "
    "%(storage_history_relation_id)s::text)), "
    "storage_receipt_graph AS (SELECT k.kind, to_jsonb(p) AS receipt, to_jsonb(b) AS brane, "
    "to_jsonb(c) AS creation, to_jsonb(r) AS relation, "
    "(SELECT COALESCE(jsonb_agg(to_jsonb(rp) - 'relation_id' ORDER BY rp.position), '[]'::jsonb) "
    "FROM (SELECT * FROM relation_participants WHERE relation_id=r.id "
    "ORDER BY position LIMIT 3) rp) AS participants, "
    "(SELECT COUNT(*) FROM (SELECT touched.id FROM relations touched "
    "WHERE touched.relation_type=k.relation_type AND EXISTS "
    "(SELECT 1 FROM relation_participants tp WHERE tp.relation_id=touched.id "
    "AND tp.target_type='brane' AND tp.target_id=k.receipt_id) LIMIT 2) matches) AS relation_count "
    "FROM storage_receipt_keys k LEFT JOIN core_storage_history_receipts p ON p.receipt_id=k.receipt_id "
    "LEFT JOIN branes b ON b.id=k.receipt_id LEFT JOIN events c ON c.id=b.source_event_id "
    "LEFT JOIN relations r ON r.id=k.relation_id WHERE k.receipt_id IS NOT NULL) "
    "SELECT "
    + _IDENTITY_OBSERVATION_COLUMNS.replace("%s", "%(storage_initialization_kind)s")
    + ", (SELECT COALESCE(jsonb_agg(to_jsonb(e) ORDER BY e.sequence DESC), '[]'::jsonb) "
    "FROM storage_anchors e) AS anchors, "
    "(SELECT COALESCE(jsonb_agg(to_jsonb(e) ORDER BY e.sequence DESC), '[]'::jsonb) "
    "FROM storage_transitions e) AS transitions, "
    "(SELECT COALESCE(jsonb_agg(to_jsonb(r)), '[]'::jsonb) FROM storage_receipt_graph r) AS receipts, "
    "(SELECT to_jsonb(e) FROM events e WHERE e.id=(SELECT payload_json::jsonb->>'backup_event_id' "
    "FROM storage_transitions ORDER BY sequence DESC LIMIT 1)) AS backup, "
    "(SELECT to_jsonb(e) FROM (SELECT * FROM events WHERE "
    "event_type='kernel.storage.provider_admitted.v1' OR "
    "(event_type='kernel.storage.history_transitioned.v1' "
    "AND payload_json::jsonb ? 'recovery') "
    "ORDER BY sequence DESC LIMIT 1) e) AS provider, "
    "(SELECT to_jsonb(e) FROM storage_head e) AS head, "
    "(SELECT to_jsonb(e) FROM events e WHERE sequence=%(storage_cursor_sequence)s) AS cursor_event, "
    "CASE WHEN %(storage_cursor_sequence)s=(SELECT sequence FROM storage_head) THEN FALSE "
    "ELSE EXISTS(SELECT 1 FROM events WHERE sequence>%(storage_cursor_sequence)s "
    "AND sequence<=(SELECT sequence FROM storage_head) "
    "AND (event_type=ANY(%(storage_runtime_types)s) OR source=ANY(%(storage_runtime_sources)s))) "
    "END AS runtime_changed, "
    "(SELECT to_jsonb(sc) FROM core_schema_current sc WHERE singleton=1) AS schema_current, "
    "(SELECT jsonb_build_object('version',m.version,'name',m.name,'checksum',m.checksum,"
    "'outcome','applied') FROM core_schema_migrations m JOIN core_schema_current sc "
    "ON m.version=sc.terminal_version WHERE sc.singleton=1) AS migration"
)

_CURRENT_ADMISSION_FIELDS = (
    "identity_headers",
    "confirmations",
    "graph",
    "anchors",
    "transitions",
    "receipts",
    "backup",
    "provider",
    "head",
    "cursor_event",
    "runtime_changed",
    "schema_current",
    "migration",
)


def current_admission_query_parts(*, expected_history=None, cursor=None, namespace_pin=None):
    """Expose an exact PostgreSQL envelope for a caller-owned composite read.

    PostgreSQL keeps original payload text inside its JSONB envelope. The outer
    scalar key and all exposed columns/bindings have a storage_ namespace.
    """
    anchor_id = None if expected_history is None else expected_history.anchor_id
    history_id = (
        None
        if expected_history is None or expected_history.transition_event_id is None
        else expected_history.history_id
    )
    runtime_types, runtime_sources = preparation_event_filter(True)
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
        "storage_runtime_types": list(runtime_types),
        "storage_runtime_sources": list(runtime_sources),
    }
    statement = _CURRENT_ADMISSION_SQL
    fields = _CURRENT_ADMISSION_FIELDS
    if namespace_pin is not None:
        from branespace.data_layer.postgresql.database.connection import RefreshNamespacePin

        if type(namespace_pin) is not RefreshNamespacePin:
            raise CoreStorageUnavailable("Selected PostgreSQL namespace is unavailable.")
        parameters["storage_namespace_pin"] = namespace_pin.namespace
        statement += (
            ", pg_catalog.current_database() AS database_name, "
            "pg_catalog.current_schema() AS namespace_name, "
            "pg_catalog.current_schemas(true) AS namespace_path, "
            "(SELECT nspname FROM pg_catalog.pg_namespace "
            "WHERE oid=pg_catalog.pg_my_temp_schema()) AS temporary_namespace, "
            "EXISTS(SELECT 1 FROM pg_catalog.pg_namespace "
            "WHERE nspname=%(storage_namespace_pin)s) AS namespace_present"
        )
        fields += _NAMESPACE_FIELDS
    return (
        ("storage_admission AS (" + statement + ")",),
        (
            "SELECT 'storage_admission' AS record_role,'1' AS record_key,0 AS record_position "
            "FROM storage_admission",
        ),
        tuple(f"storage_admission.{name} AS storage_{name}" for name in fields),
        ("LEFT JOIN storage_admission ON k.record_role='storage_admission' AND k.record_key='1'",),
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
    namespace_pin=None,
    schema_manifest=None,
):
    """Validate supplied storage evidence only; no SQL or authority acquisition."""
    try:
        values = [row for row in records if row["record_role"].startswith("storage_")]
        if len(values) != 1 or (
            values[0]["record_role"],
            values[0]["record_key"],
            values[0]["record_position"],
        ) != ("storage_admission", "1", 0):
            raise ValueError
        observed = {name: values[0]["storage_" + name] for name in _CURRENT_ADMISSION_FIELDS}
        if namespace_pin is not None:
            require_namespace_observation(values[0], namespace_pin)
        return _current_admission_from_observation(
            observed,
            expected_store_id=expected_store_id,
            expected_identity=expected_identity,
            expected_revision=expected_revision,
            expected_history=expected_history,
            cursor=cursor,
            migrations=migrations,
            admission_migration_digest=admission_migration_digest,
            schema_manifest=schema_manifest,
        )
    except ValueError, TypeError, KeyError, AttributeError:
        raise CoreStorageUnavailable("Current storage evidence is unavailable.") from None


_NAMESPACE_FIELDS = (
    "database_name",
    "namespace_name",
    "namespace_path",
    "temporary_namespace",
    "namespace_present",
)


def require_namespace_observation(row, pin):
    """Reject schema fallback or shadowing before any closed facts are released."""
    from branespace.data_layer.postgresql.database.connection import RefreshNamespacePin

    if type(pin) is not RefreshNamespacePin:
        raise CoreStorageUnavailable("Selected PostgreSQL namespace is unavailable.")
    try:
        temporary = row["storage_temporary_namespace"]
        path = row["storage_namespace_path"]
        expected = [pin.namespace, "pg_catalog"]
        if temporary is not None:
            if type(temporary) is not str or not temporary.startswith("pg_temp_"):
                raise ValueError
            expected.append(temporary)
        if (
            type(path) is not list
            or any(type(item) is not str for item in path)
            or path != expected
            or row["storage_database_name"] != pin.database
            or row["storage_namespace_name"] != pin.namespace
            or row["storage_namespace_present"] is not True
        ):
            raise ValueError
    except ValueError, TypeError, KeyError:
        raise CoreStorageUnavailable("Selected PostgreSQL namespace is unavailable.") from None


def read_current_admission(
    connection,
    *,
    expected_store_id=None,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    cursor=None,
    migrations=None,
    admission_migration_digest=None,
    include_visit_heads=False,
):
    """Acquire exact current evidence in one already-owned PostgreSQL snapshot."""
    if connection.info.transaction_status != TransactionStatus.INTRANS:
        raise CoreStorageUnavailable("Current storage observation requires an owned snapshot.")
    return _read_current_admission(
        connection,
        expected_store_id=expected_store_id,
        expected_identity=expected_identity,
        expected_revision=expected_revision,
        expected_history=expected_history,
        cursor=cursor,
        migrations=migrations,
        admission_migration_digest=admission_migration_digest,
        include_visit_heads=include_visit_heads,
    )


_CURRENT_ADMISSION_READER = read_current_admission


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
    include_visit_heads=False,
):
    """Complete single-statement evidence for owned snapshots and fixed host reads."""
    from branespace.data_layer.common.transactions.admission_rows import (
        include_visit_parts,
        with_visit_heads,
    )

    if migrations is None:
        migrations, schema_manifest = installed_schema("postgresql")
    else:
        schema_manifest = compiled_manifest(migrations)
    parts = current_admission_query_parts(
        expected_history=expected_history,
        cursor=cursor,
    )
    ctes, keys, columns, joins, parameters = (
        include_visit_parts(parts, "postgresql", include_visit_heads)
        if include_visit_heads
        else parts
    )
    statement = (
        "WITH "
        + ",\n".join((*ctes, "storage_keys AS (" + " UNION ALL ".join(keys) + ")"))
        + "\nSELECT k.record_role,k.record_key,k.record_position,"
        + ",".join(columns)
        + " FROM storage_keys k\n"
        + "\n".join(joins)
    )
    records = connection.execute(statement, parameters).fetchall()
    observation = decode_current_admission_records(
        records,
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
    return (
        with_visit_heads(observation, records, include_visit_heads)
        if include_visit_heads
        else observation
    )


def _current_admission_from_observation(
    observed,
    *,
    expected_store_id,
    expected_identity,
    expected_revision,
    expected_history,
    cursor,
    migrations,
    admission_migration_digest,
    schema_manifest=None,
):
    identity = _identity_from_observation(
        observed, expected_store_id=expected_store_id, migrations=migrations
    )
    receipts = {}
    for value in observed["receipts"]:
        receipts[value["kind"]] = StorageReceiptEvidence(
            value["receipt"],
            None if value["brane"] is None else _brane(value["brane"]),
            None if value["creation"] is None else _event(value["creation"]),
            None
            if value["relation"] is None
            else _relation(value["relation"], value["participants"]),
            value["relation_count"],
        )
    provider = None if observed["provider"] is None else _event(observed["provider"])
    manifest = compiled_manifest(migrations) if schema_manifest is None else schema_manifest
    require_schema_current(
        observed["schema_current"],
        observed["migration"],
        manifest=manifest,
        identity=identity,
        initialization=_event(observed["confirmations"][0]),
        provider=provider,
    )
    if provider is not None and expected_revision is not None:
        selected_digest = admission_migration_digest or manifest.digest
        actual_digest = (
            _parse(provider, CoreHistoryTransition).recovery.migration_digest
            if provider.event_type == CORE_HISTORY_TRANSITION_EVENT
            else provider.payload["migration_digest"]
        )
        if actual_digest != selected_digest:
            raise CoreStorageUnavailable("PostgreSQL current provider schema differs.")
    graph = observed["graph"]
    facts = CurrentAdmissionEvidence(
        identity,
        _event(observed["confirmations"][0]),
        _brane(graph["brane"]),
        _event(graph["creation"]),
        tuple(_event(value) for value in observed["anchors"]),
        tuple(_event(value) for value in observed["transitions"]),
        receipts.get("anchor"),
        receipts.get("history"),
        None if observed["backup"] is None else _event(observed["backup"]),
        provider,
        tuple(observed["head"][key] for key in ("sequence", "id", "event_type", "source")),
        None if observed["cursor_event"] is None else _event(observed["cursor_event"]),
        observed["runtime_changed"],
    )
    return validate_current_admission(
        facts,
        expected_identity=expected_identity,
        expected_revision=expected_revision,
        expected_history=expected_history,
        cursor=cursor,
        schema_revision=observed["schema_current"]["revision"],
    )


class PostgreSQLHistoryReader:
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
                self._connection, expected_store_id=self._expected_store_id
            )

        observations = getattr(self._transactions, "observations", None)
        if (
            observations is not None
            and type(self) is PostgreSQLHistoryReader
            and self._transactions._connection is self._connection
        ):
            return observations.read((PostgreSQLHistoryReader, self._expected_store_id), read)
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
        with history_snapshot(self._connection):
            current = self.current(scope=scope)
            from branespace.data_layer.common.transactions.admission_rows import history_interval

            crossed = history_interval(self._connection, event_sequence, end, dialect="postgresql")
            if current.transition_sequence is None or event_sequence >= current.transition_sequence:
                historical = current
            else:
                historical = PostgreSQLHistoryStore(self._connection, self._transactions)._inspect(
                    self._expected_store_id, at_sequence=event_sequence
                )
            if history_id != historical.history_id or crossed:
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
    connection, *, expected_store_id=None, expected_history=None, migrations=None
):
    """Inspection does not grant admission; ordinary callers must require an exact pin."""
    with history_snapshot(connection):
        store = PostgreSQLHistoryStore(connection, PostgreSQLUnitOfWork(connection))
        result = store._inspect(expected_store_id, migrations=migrations)
        if expected_history is not None and result != expected_history:
            raise CoreStorageUnavailable("Core history differs from its admitted history.")
        return result


class PostgreSQLHistoryStore:
    """Operator persistence; caller owns the transaction, exclusion and external anchor."""

    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions
        self._events = PostgreSQLEventStore(connection, transactions)
        self._branes = PostgreSQLBraneStore(connection, transactions)
        self._relations = PostgreSQLRelationStore(connection, transactions)

    def _heads(self, at_sequence):
        """Fresh bounded facts and projection coordinates in one database read."""
        cutoff = (2**63 - 1) if at_sequence is None else at_sequence
        return self._connection.execute(
            "SELECT " + _IDENTITY_OBSERVATION_COLUMNS + ", "
            "(SELECT COALESCE(jsonb_agg(to_jsonb(e) ORDER BY e.sequence DESC), '[]'::jsonb) "
            "FROM (SELECT * FROM events WHERE event_type = %s "
            "ORDER BY sequence DESC LIMIT 2) e) AS anchors, "
            "(SELECT COALESCE(jsonb_agg(to_jsonb(e) ORDER BY e.sequence DESC), '[]'::jsonb) "
            "FROM (SELECT * FROM events WHERE event_type = %s AND sequence <= %s "
            "ORDER BY sequence DESC LIMIT 2) e) AS transitions, "
            "(SELECT COUNT(*) FROM (SELECT 1 FROM core_storage_history_receipts "
            "WHERE kind='anchor' LIMIT 2) a) AS anchor_count, "
            "EXISTS(SELECT 1 FROM core_storage_history_receipts) AS has_receipts, "
            "(SELECT r.source_event_id FROM core_storage_history_receipts r "
            "JOIN events e ON e.id = r.source_event_id WHERE r.kind = 'history' "
            "AND e.sequence <= %s ORDER BY e.sequence DESC LIMIT 1) AS latest_projection",
            (
                CORE_STORE_INITIALIZED_EVENT,
                CORE_ANCHOR_ENROLLED_EVENT,
                CORE_HISTORY_TRANSITION_EVENT,
                cutoff,
                cutoff,
            ),
        ).fetchone()

    def _projection(self, event, value, receipt_id, kind, brane_type, relation_type):
        row = self._connection.execute(
            "SELECT * FROM core_storage_history_receipts WHERE receipt_id = %s", (receipt_id,)
        ).fetchone()
        if row != {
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

    def _inspect(self, expected_store_id=None, *, at_sequence=None, migrations=None):
        heads = self._heads(at_sequence)
        identity = _identity_from_observation(
            heads, expected_store_id=expected_store_id, migrations=migrations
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
        self._connection.execute(
            "INSERT INTO core_storage_history_receipts "
            "(receipt_id, kind, source_event_id, payload_digest) VALUES (%s, %s, %s, %s)",
            (receipt_id, kind, event.id, storage_payload_digest(value.to_payload())),
        )
        if type(value) is CoreHistoryTransition and value.recovery is not None:
            from branespace.data_layer.common.transactions.schema_current.maintenance import (
                complete,
            )

            complete(
                self._connection,
                dialect="postgresql",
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
        prior = self._connection.execute(
            "SELECT * FROM events WHERE event_type = %s "
            "AND payload_json::jsonb->>'restore_id' COLLATE \"C\" = %s ORDER BY sequence LIMIT 2",
            (CORE_HISTORY_TRANSITION_EVENT, transition.restore_id),
        ).fetchall()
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
