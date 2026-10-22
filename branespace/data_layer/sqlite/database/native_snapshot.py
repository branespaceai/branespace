"""Native personal SQLite snapshots with exact schema, rows and allocator evidence."""

import hashlib
import math
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from functools import lru_cache
from pathlib import Path
from threading import get_ident

from branespace.data_layer.sqlite.database.manager import (
    applied_migrations,
    connect_readonly_database,
    load_migrations,
    migration_compatibility_problem,
    run_migrations,
)
from branespace.data_layer.sqlite.extensions.domain_records.recovery import RetainedRecordCatalog
from branespace.data_layer.sqlite.runtime.initialization import _HEADER_SQL
from branespace.data_layer.sqlite.runtime.provider_selection import (
    _require_personal_namespace,
    migration_manifest_digest,
    require_selected_revision,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreStorageFingerprint,
    CoreStorageUnavailable,
    storage_payload_digest,
)
from branespace.kernel.ports.substrate.transactions import TransactionError


def _catalog(connection):
    return tuple(
        tuple(row)
        for row in connection.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_schema WHERE sql IS NOT NULL ORDER BY name"
        )
    )


@lru_cache(maxsize=4)
def _fixed_catalog(migrations):
    # Build from shipped SQL, never from archive-supplied statements. Immutable
    # definitions are reusable within this exact running adapter artifact.
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        for statement in _HEADER_SQL:
            connection.execute(statement)
        run_migrations(connection, migrations)
        return _catalog(connection)


def require_catalog(connection, *, migrations=None):
    selected = load_migrations() if migrations is None else migrations
    if migration_compatibility_problem(applied=applied_migrations(connection), expected=selected):
        raise CoreStorageUnavailable("SQLite backup requires the admitted current schema.")
    fixed = {row[1]: row for row in _fixed_catalog(selected)}
    actual = _catalog(connection)
    indexed = {row[1]: row for row in actual}
    if any(indexed.get(name) != expected for name, expected in fixed.items()):
        raise CoreStorageUnavailable("SQLite backup schema differs from the selected adapter.")
    # Plugin tables are admitted by canonical preparation receipts and exact SQL
    # digests, not a caller-chosen name or prefix. Pending preparation stays pending.
    RetainedRecordCatalog(connection).inspect()
    dynamic = {
        row[0] for row in connection.execute("SELECT object_name FROM plugin_record_field_objects")
    }
    if set(indexed) - set(fixed) - dynamic:
        raise CoreStorageUnavailable("SQLite backup contains unexplained schema objects.")
    return actual


def _identifier(value):
    if (
        type(value) is not str
        or not value
        or not value.isascii()
        or not value.replace("_", "a").isalnum()
    ):
        raise CoreStorageUnavailable("SQLite snapshot identifier is invalid.")
    return '"' + value + '"'


def _part(digest, value):
    digest.update(len(value).to_bytes(8, "big"))
    digest.update(value)


def _value(value):
    if value is None:
        return b"N"
    if type(value) is int:
        return b"I" + str(value).encode("ascii")
    if type(value) is str:
        return b"S" + value.encode("utf-8")
    if type(value) is bytes:
        return b"X" + value
    if type(value) is float and math.isfinite(value):
        return b"F" + value.hex().encode("ascii")
    raise CoreStorageUnavailable("SQLite snapshot contains an unsupported value.")


def fingerprint(
    connection,
    revision,
    history,
    *,
    require_active,
    migrations=None,
    admission_migration_digest=None,
):
    selected = load_migrations() if migrations is None else migrations
    schema_digest = migration_manifest_digest(selected)
    # A recovery copy has the target schema but still retains the original
    # canonical admission. Only publication of its restore receipt advances it.
    admission_digest = (
        schema_digest if admission_migration_digest is None else admission_migration_digest
    )
    require_active()
    if not connection.in_transaction:
        raise CoreStorageUnavailable("SQLite fingerprint requires a coherent read snapshot.")
    _require_personal_namespace(connection, expected_history=history)
    require_selected_revision(
        connection,
        revision,
        migration_digest=admission_digest,
        expected_history=history,
    )
    catalog = require_catalog(connection, migrations=selected)
    with closing(connection.execute("PRAGMA quick_check")) as integrity:
        valid = tuple(map(tuple, integrity.fetchmany(2))) == (("ok",),)
    if not valid:
        raise CoreStorageUnavailable("SQLite backup integrity check failed.")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise CoreStorageUnavailable("SQLite backup contains broken references.")
    if (
        connection.execute(
            "SELECT 1 FROM events WHERE event_type='kernel.plugin.migration.succeeded' "
            "AND source='kernel.plugins' LIMIT 1"
        ).fetchone()
        is not None
    ):
        raise CoreStorageUnavailable("SQLite backup cannot admit legacy split-store history.")
    digest, counts = hashlib.sha256(), []
    without_rowid = {
        row[1] for row in connection.execute("PRAGMA table_list") if row[0] == "main" and row[4]
    }
    for _, table, _, _ in (row for row in catalog if row[0] == "table"):
        if table == "sqlite_sequence":
            continue
        require_active()
        columns = tuple(connection.execute("PRAGMA table_xinfo(" + _identifier(table) + ")"))
        names = [row[1] for row in columns]
        order = [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]]
        if table not in without_rowid:
            alias = next((key for key in ("rowid", "_rowid_", "oid") if key not in names), None)
            if alias is None:
                raise CoreStorageUnavailable("SQLite snapshot row order is unavailable.")
            order.append(alias)
        if not order:
            raise CoreStorageUnavailable("SQLite snapshot table has no deterministic key.")
        _part(digest, table.encode("ascii"))
        _part(digest, storage_payload_digest(names).encode("ascii"))
        query = (
            "SELECT "
            + ",".join(_identifier(name) for name in names)
            + " FROM "
            + _identifier(table)
            + " ORDER BY "
            + ",".join(_identifier(name) for name in order)
        )
        count = 0
        with closing(connection.execute(query)) as records:
            for values in records:
                if count % 32 == 0:
                    require_active()
                _part(digest, b"row")
                for value in values:
                    _part(digest, _value(value))
                count += 1
        _part(digest, str(count).encode("ascii"))
        counts.append((table, count))
    # AUTOINCREMENT can exceed MAX(id) after a deletion. Preserve the native
    # high-water state, not an inferred next identifier.
    sequences = tuple(
        map(tuple, connection.execute("SELECT name,seq FROM sqlite_sequence ORDER BY name"))
    )
    head = connection.execute(
        "SELECT id,sequence FROM events ORDER BY sequence DESC LIMIT 1"
    ).fetchone()
    if head is None:
        raise CoreStorageUnavailable("SQLite backup event prefix is missing.")
    require_active()
    return CoreStorageFingerprint(
        history,
        schema_digest,
        storage_payload_digest(catalog),
        digest.hexdigest(),
        storage_payload_digest(sequences),
        head[0],
        head[1],
        tuple(counts),
    )


def file_identity(path):
    if not isinstance(path, Path) or not path.is_absolute() or path.resolve() != path:
        raise CoreStorageUnavailable("SQLite backup path must be canonical and absolute.")
    status = path.lstat()
    if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1:
        raise CoreStorageUnavailable("SQLite backup requires a direct single-link file.")
    return status.st_dev, status.st_ino, status.st_mode


class SQLiteSnapshot:
    def __init__(
        self,
        path,
        identity,
        connection,
        transactions,
        scope,
        revision,
        history,
        deadline,
        *,
        migrations=None,
    ):
        self._path, self._identity, self._connection = path, identity, connection
        self._transactions, self._scope = transactions, scope
        self.revision, self.history, self._deadline = revision, history, deadline
        self.migrations = load_migrations() if migrations is None else migrations
        self._thread, self._closed = get_ident(), False

    def require_active(self):
        if self._closed or self._thread != get_ident() or time.monotonic() >= self._deadline:
            raise CoreStorageUnavailable("SQLite snapshot custody or deadline is unavailable.")
        try:
            self._transactions.require_active(self._scope)
            if not self._connection.in_transaction or file_identity(self._path) != self._identity:
                raise CoreStorageUnavailable("SQLite snapshot source custody changed.")
        except TransactionError:
            raise CoreStorageUnavailable("SQLite snapshot writer exclusion was lost.") from None

    def fingerprint(self):
        return fingerprint(
            self._connection,
            self.revision,
            self.history,
            require_active=self.require_active,
            migrations=self.migrations,
        )

    def progress(self):
        # SQLite turns callback exceptions into SQLITE_INTERRUPT. Check again
        # outside SQLite when reporting failure; no SQL/value diagnostics escape.
        self.require_active()
        return 0


@contextmanager
def native_snapshot(path, revision, history, *, timeout=300, migrations=None):
    """Caller retains personal process maintenance; this owns native write exclusion."""
    if type(timeout) is not int or not 1 <= timeout <= 300:
        raise CoreStorageUnavailable("SQLite snapshot deadline is invalid.")
    deadline = time.monotonic() + timeout
    try:
        identity = file_identity(path)
        with closing(
            sqlite3.connect(
                path.as_uri() + "?mode=rw",
                uri=True,
                isolation_level=None,
                timeout=0,
            )
        ) as control:
            control.row_factory = sqlite3.Row
            control.execute("PRAGMA foreign_keys=ON")
            # Backup observes the existing journal policy. Opening ordinary
            # writable connections would try to change WAL back to DELETE.
            if control.execute("PRAGMA journal_mode").fetchone()[0].lower() != "delete":
                raise CoreStorageUnavailable(
                    "SQLite native capture requires the admitted DELETE journal mode."
                )
            transactions = SQLiteUnitOfWork(control)
            with (
                transactions.transaction() as scope,
                closing(connect_readonly_database(path, busy_timeout_ms=0)) as source,
                sqlite_read_snapshot(source),
            ):
                snapshot = SQLiteSnapshot(
                    path,
                    identity,
                    source,
                    transactions,
                    scope,
                    revision,
                    history,
                    deadline,
                    migrations=migrations,
                )
                source.set_progress_handler(snapshot.progress, 1000)
                try:
                    snapshot.require_active()
                    _require_personal_namespace(source, expected_history=history)
                    require_selected_revision(
                        source,
                        revision,
                        migration_digest=migration_manifest_digest(snapshot.migrations),
                        expected_history=history,
                    )
                    yield snapshot
                    snapshot.require_active()
                finally:
                    snapshot._closed = True
                    source.set_progress_handler(None, 0)
    except sqlite3.Error, OSError:
        raise CoreStorageUnavailable("SQLite native snapshot could not be confirmed.") from None
