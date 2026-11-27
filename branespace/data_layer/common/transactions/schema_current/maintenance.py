"""Exclusive-operator maintenance of derived current schema evidence.

The existing native migration receipts remain authoritative recovery evidence.
Only explicit initialization/maintenance/restore writers call these helpers;
ordinary current readers never create or repair this projection.
"""

from dataclasses import dataclass

from branespace.kernel.domain.substrate.storage import (
    CORE_HISTORY_TRANSITION_EVENT,
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_INITIALIZED_EVENT,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)


def _native(dialect):
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.database import manager as migrations
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row as event
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork as uow

        return None, migrations, event, uow
    if dialect == "postgresql":
        from branespace.data_layer.postgresql.database import migrations
        from branespace.data_layer.postgresql.substrate.events import _event as event
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            PostgreSQLUnitOfWork as uow,
        )

        return None, migrations, event, uow
    if dialect == "mysql":
        from branespace.data_layer.mysql.database import migrations, statements
        from branespace.data_layer.mysql.substrate.events import _event as event
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork as uow
    elif dialect == "oracle":
        from branespace.data_layer.oracle.database import migrations, statements
        from branespace.data_layer.oracle.substrate.events import _event as event
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork as uow
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.database import migrations, statements
        from branespace.data_layer.sqlserver.substrate.events import _event as event
        from branespace.data_layer.sqlserver.transactions.unit_of_work import (
            SQLServerUnitOfWork as uow,
        )
    else:
        raise CoreStorageUnavailable("Schema maintenance adapter is unavailable.")
    return statements, migrations, event, uow


def _bind(dialect, name):
    return ":" + name if dialect in {"sqlite", "oracle"} else "%(" + name + ")s"


def _read(connection, dialect, statement, parameters=None):
    statements, _, _, _ = _native(dialect)
    if statements is not None:
        return statements.rows(connection, statement, parameters)
    cursor = connection.execute(statement, {} if parameters is None else parameters)
    try:
        names = tuple(column[0] for column in cursor.description)
        return tuple(
            dict(row) if hasattr(row, "keys") else dict(zip(names, row, strict=True))
            for row in cursor.fetchall()
        )
    finally:
        cursor.close()


def _write(connection, dialect, statement, parameters):
    statements, _, _, _ = _native(dialect)
    if statements is not None:
        return statements.execute(connection, statement, parameters)
    cursor = connection.execute(statement, parameters)
    try:
        return cursor.rowcount
    finally:
        cursor.close()


def _bound(statement, dialect, limit=2):
    if dialect == "sqlserver":
        return statement.replace("SELECT ", f"SELECT TOP ({limit}) ", 1)
    return statement + (
        f" FETCH FIRST {limit} ROWS ONLY" if dialect == "oracle" else f" LIMIT {limit}"
    )


def _exists(connection, dialect):
    sql = {
        "sqlite": "SELECT name FROM sqlite_master WHERE type='table' AND name='core_schema_current'",
        "postgresql": "SELECT to_regclass('core_schema_current') AS name",
        "mysql": (
            "SELECT TABLE_NAME AS name FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='core_schema_current'"
        ),
        "oracle": "SELECT table_name AS name FROM user_tables WHERE table_name='CORE_SCHEMA_CURRENT'",
        "sqlserver": "SELECT OBJECT_ID(%(table_name)s,'U') AS name",
    }[dialect]
    parameters = (
        {"table_name": "[" + connection.destination.namespace + "].[core_schema_current]"}
        if dialect == "sqlserver"
        else None
    )
    records = _read(connection, dialect, sql, parameters)
    if len(records) > 1:
        raise CoreStorageUnavailable("Current schema projection is ambiguous.")
    return bool(records and records[0]["name"] is not None)


def _head(connection, dialect):
    return decode_head(
        _read(connection, dialect, _bound("SELECT * FROM core_schema_current", dialect))
    )


def decode_head(records):
    """Validate the same bounded projection when composed with native context."""
    from branespace.data_layer.common.transactions.schema_current import COLUMNS

    if len(records) != 1:
        raise CoreStorageUnavailable("Current schema projection is missing or ambiguous.")
    value = records[0]
    if (
        set(value) != set(COLUMNS)
        or value["singleton"] != 1
        or type(value["singleton"]) is not int
        or value["format_version"] != 1
        or type(value["format_version"]) is not int
        or type(value["revision"]) is not int
        or not 0 <= value["revision"] < 2**63 - 1
        or type(value["complete"]) is not int
        or value["complete"] not in (0, 1)
        or value["complete"] == 1
        and (value["revision"] < 1 or value["store_id"] is None)
    ):
        raise CoreStorageUnavailable("Current schema projection is malformed.")
    return value


def _replace(connection, dialect, before, after):
    values = {"new_" + key: value for key, value in after.items()}
    conditions = []
    for key, value in before.items():
        if value is None:
            conditions.append(key + " IS NULL")
        else:
            values["old_" + key] = value
            conditions.append(key + "=" + _bind(dialect, "old_" + key))
    statement = (
        "UPDATE core_schema_current SET "
        + ",".join(key + "=" + _bind(dialect, "new_" + key) for key in after)
        + " WHERE "
        + " AND ".join(conditions)
    )
    if _write(connection, dialect, statement, values) != 1:
        raise CoreStorageUnavailable("Current schema projection changed during maintenance.")


def invalidate(connection, dialect):
    """Durably invalidate before DDL dispatch; never commit a caller's writer.

    Absence is permitted only for the explicit legacy/fresh migration path before
    this projection's own DDL. Once present, missing or malformed rows reject.
    """
    if not _exists(connection, dialect):
        return None

    def change():
        before = _head(connection, dialect)
        if before["complete"] == 0:
            return before["revision"]
        after = dict(before, complete=0, revision=before["revision"] + 1)
        _replace(connection, dialect, before, after)
        return after["revision"]

    # Transactional DDL owners may invalidate within their existing atomic
    # scope. Never commit it here. Nontransactional DDL adapters must enter
    # without a writer so invalidation is durable before the next dispatch.
    if dialect == "sqlite" and connection.in_transaction:
        return change()
    if dialect == "postgresql":
        from psycopg.pq import TransactionStatus

        if connection.info.transaction_status == TransactionStatus.INTRANS:
            return change()
    _, _, _, uow = _native(dialect)
    transactions = uow(connection)
    with transactions.transaction():
        return change()


@dataclass(frozen=True, slots=True)
class _ProfileChange:
    connection_id: int
    dialect: str
    head: tuple[tuple[str, object], ...]
    identity: CoreStoreIdentity


def _uninitialized_profile(connection, dialect, head):
    seed = {key: None for key in head}
    seed.update(singleton=1, format_version=1, revision=0, complete=0)
    return head == seed and not _read(
        connection, dialect, _bound("SELECT id FROM events", dialect, limit=1)
    )


def begin_profile_change(connection, dialect):
    """Invalidate an admitted structural profile under existing exclusive custody.

    Grant and native-record owners retain their own maintenance exclusion and
    exact mutation receipts. This token only pairs their profile invalidation
    with its eventual verified completion; it grants no mutation authority.
    A failed/unknown mutation leaves the durable projection non-ready.
    Scoped online vector preparation must not use this global invalidation.
    """
    before = _head(connection, dialect)
    # Initial infrastructure grants can precede canonical initialization. Such
    # a store has never admitted runtime reuse and must remain non-ready until
    # its ordinary initialization writer publishes the canonical source.
    if _uninitialized_profile(connection, dialect, before):
        return None
    _, _, event, _ = _native(dialect)
    records = _read(
        connection,
        dialect,
        "SELECT * FROM events WHERE id=" + _bind(dialect, "initialization"),
        {"initialization": before["initialization_event_id"]},
    )
    if len(records) != 1:
        raise CoreStorageUnavailable("Profile maintenance requires canonical initialization.")
    initialization = event(records[0])
    identity = CoreStoreIdentity(**initialization.payload)
    if (
        initialization.event_type != CORE_STORE_INITIALIZED_EVENT
        or identity.store_id != before["store_id"]
        or before["source_event_id"] is None
    ):
        raise CoreStorageUnavailable("Profile maintenance initialization differs.")
    from branespace.data_layer.common.transactions.connections import local_storage_changes

    local_storage_changes(identity).invalidate_structure()
    revision = invalidate(connection, dialect)
    expected = dict(before, complete=0, revision=revision)
    if _head(connection, dialect) != expected:
        raise CoreStorageUnavailable("Profile invalidation changed outside its owner.")
    return _ProfileChange(id(connection), dialect, tuple(expected.items()), identity)


def complete_profile_change(connection, dialect, change, *, transactions, scope):
    """Publish only after the caller has verified its complete native profile.

    The caller still holds the same exclusive custody and verifies physical
    objects/grants, including the runtime principal's independent view, before
    entering this final writer. This function rechecks canonical/migration
    evidence and exact invalidation identity; it cannot repair a partial change.
    """
    transactions.require_active_for_connection(scope, connection=connection)
    if change is None and _uninitialized_profile(connection, dialect, _head(connection, dialect)):
        return None
    if (
        type(change) is not _ProfileChange
        or change.connection_id != id(connection)
        or change.dialect != dialect
        or _head(connection, dialect) != dict(change.head)
    ):
        raise CoreStorageUnavailable("Profile completion lost its exact invalidation.")
    from branespace.data_layer.common.transactions.connections import local_storage_changes

    local_storage_changes(change.identity).invalidate_structure()
    # Native record preparation commits its intent before any DDL/grant. A
    # later unrelated successful operation cannot settle an earlier unknown
    # native outcome. Online vector slots use their own scoped receipts and
    # intentionally do not participate in this global record-profile gate.
    for table in ("plugin_record_schema_preparations", "plugin_record_field_layouts"):
        if _read(
            connection,
            dialect,
            _bound(
                f"SELECT completion_event_id FROM {table} WHERE completion_event_id IS NULL",
                dialect,
                limit=1,
            ),
        ):
            raise CoreStorageUnavailable("Profile completion requires settled record preparation.")
    return complete(
        connection,
        dialect=dialect,
        identity=change.identity,
        source_event_id=dict(change.head)["source_event_id"],
        transactions=transactions,
        scope=scope,
    )


def _verified_migrations(connection, dialect, selected):
    _, native, _, _ = _native(dialect)
    values = native.load_migrations() if selected is None else tuple(selected)
    if dialect == "sqlite":
        values = native.prepare_migrations(values)
        if (
            native.migration_compatibility_problem(
                applied=native.applied_migrations(connection), expected=values
            )
            is not None
        ):
            raise CoreStorageUnavailable("Schema completion requires exact migration receipts.")
    else:
        native.require_migration_history(connection, complete=True, migrations=values)
    return values


def _sources(connection, dialect, identity, source_event_id):
    _, _, event, _ = _native(dialect)
    rows = _read(
        connection,
        dialect,
        _bound("SELECT * FROM events WHERE event_type=" + _bind(dialect, "kind"), dialect),
        {"kind": CORE_STORE_INITIALIZED_EVENT},
    )
    if len(rows) != 1:
        raise CoreStorageUnavailable("Schema completion requires canonical initialization.")
    initialization = event(rows[0])
    predicate = (
        "event_type="
        + _bind(dialect, "provider")
        + " OR (event_type="
        + _bind(dialect, "history")
        + " AND "
        + {
            "sqlite": "json_type(payload_json,'$.recovery')='object'",
            "postgresql": "payload_json::jsonb ? 'recovery'",
            "mysql": "(JSON_TYPE(JSON_EXTRACT(payload_json,'$.recovery')) COLLATE "
            "utf8mb4_0900_bin)='OBJECT'",
            "oracle": "JSON_EXISTS(payload_json,'$.recovery')",
            "sqlserver": "JSON_QUERY(payload_json,'$.recovery') IS NOT NULL",
        }[dialect]
        + ")"
    )
    rows = _read(
        connection,
        dialect,
        _bound("SELECT * FROM events WHERE " + predicate + " ORDER BY sequence DESC", dialect),
        {"provider": CORE_PROVIDER_ADMITTED_EVENT, "history": CORE_HISTORY_TRANSITION_EVENT},
    )
    providers = tuple(event(row) for row in rows)
    source = providers[0] if providers else initialization
    if (
        type(identity) is not CoreStoreIdentity
        or initialization.payload != identity.to_payload()
        or source.id != source_event_id
    ):
        raise CoreStorageUnavailable(
            "Schema completion source is not the current canonical admission."
        )
    return initialization, providers


def complete(
    connection, *, dialect, identity, source_event_id, transactions, scope, migrations=None
):
    """Publish full-verified evidence atomically inside its canonical source writer."""
    from branespace.data_layer.common.transactions.schema_current import (
        compiled_manifest,
        require_schema_current,
    )

    transactions.require_active_for_connection(scope, connection=connection)
    selected = _verified_migrations(connection, dialect, migrations)
    if not _exists(connection, dialect):
        if any(item.name.endswith("schema_current") for item in selected):
            raise CoreStorageUnavailable("Selected schema is missing its current projection.")
        return None  # Explicit old-artifact initializer/restore, never an ordinary read fallback.
    manifest = compiled_manifest(selected)
    before = _head(connection, dialect)
    initialization, providers = _sources(connection, dialect, identity, source_event_id)
    provider = providers[0] if providers else None
    after = dict(
        singleton=1,
        format_version=1,
        revision=before["revision"] + 1,
        complete=1,
        store_id=identity.store_id,
        initialization_event_id=initialization.id,
        source_event_id=source_event_id,
        migration_digest=manifest.digest,
        migration_count=manifest.count,
        terminal_version=manifest.terminal_version,
        terminal_checksum=manifest.terminal_checksum,
    )
    terminal = dict(
        version=manifest.terminal_version,
        name=manifest.terminal_name,
        checksum=manifest.terminal_checksum,
        outcome="applied",
    )
    require_schema_current(
        after,
        terminal,
        manifest=manifest,
        identity=identity,
        initialization=initialization,
        provider=provider,
    )
    if before["complete"] == 1 and dict(before, revision=after["revision"]) == after:
        return before["revision"]
    if before["store_id"] is not None:
        prior_count = before["migration_count"]
        if type(prior_count) is not int or not 1 <= prior_count <= len(selected):
            raise CoreStorageUnavailable(
                "Prior schema projection does not name an admitted prefix."
            )
        old_manifest = compiled_manifest(selected[:prior_count])
        previous = None if len(providers) < 2 else providers[1]
        if before["source_event_id"] == source_event_id:
            previous = provider
        old_terminal = dict(
            version=old_manifest.terminal_version,
            name=old_manifest.terminal_name,
            checksum=old_manifest.terminal_checksum,
            outcome="applied",
        )
        require_schema_current(
            dict(before, complete=1),
            old_terminal,
            manifest=old_manifest,
            identity=identity,
            initialization=initialization,
            provider=previous,
        )
    elif any(
        before[key] is not None
        for key in (
            "initialization_event_id",
            "source_event_id",
            "migration_digest",
            "migration_count",
            "terminal_version",
            "terminal_checksum",
        )
    ):
        raise CoreStorageUnavailable("Incomplete schema projection has partial coordinates.")
    _replace(connection, dialect, before, after)
    return after["revision"]
