"""Bounded SQLServer native snapshots and exact Core row/sequence fingerprints."""

import hashlib
import math
import time
from contextlib import closing, contextmanager
from decimal import Decimal
from threading import get_ident

from branespace.data_layer.sqlserver.database.catalog import (
    identifier,
    require_catalog,
    sequence_states,
)
from branespace.data_layer.sqlserver.database.migrations import manifest_digest
from branespace.data_layer.sqlserver.database.statements import row, rows
from branespace.data_layer.sqlserver.runtime.history import SQLServerHistoryReader
from branespace.data_layer.sqlserver.runtime.provider_selection import require_selected_revision
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreStorageFingerprint,
    CoreStorageUnavailable,
    storage_payload_digest,
)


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
        return b"X" + value.hex().encode("ascii")
    if type(value) is Decimal and value.is_finite():
        return b"D" + str(value).encode("ascii")
    if type(value) is float and math.isfinite(value):
        return b"F" + value.hex().encode("ascii")
    raise CoreStorageUnavailable("SQLServer snapshot contains an unsupported value.")


def table_columns(catalog, table):
    return tuple(
        sorted(
            (
                item
                for item in catalog["columns"]
                if item["table_name"] == table and not item["is_computed"]
            ),
            key=lambda item: item["column_id"],
        )
    )


def primary_columns(connection, table):
    result = rows(
        connection,
        "SELECT c.name AS column_name FROM sys.indexes i JOIN sys.tables t ON t.object_id=i.object_id "
        "JOIN sys.index_columns ic ON ic.object_id=i.object_id AND ic.index_id=i.index_id "
        "JOIN sys.columns c ON c.object_id=ic.object_id AND c.column_id=ic.column_id "
        "WHERE t.schema_id=SCHEMA_ID() AND i.is_primary_key=1 AND t.name=%(table_name)s ORDER BY ic.key_ordinal",
        {"table_name": table},
    )
    if not result:
        raise CoreStorageUnavailable("SQLServer snapshot table has no deterministic key.")
    return tuple(item["column_name"] for item in result)


def table_rows(connection, catalog, table):
    columns = table_columns(catalog, table)
    order = primary_columns(connection, table)
    statement = (
        "SELECT "
        + ",".join(identifier(c["column_name"]) for c in columns)
        + " FROM "
        + identifier(table)
        + " ORDER BY "
        + ",".join(identifier(c) for c in order)
        + " OFFSET ? ROWS FETCH NEXT 32 ROWS ONLY"
    )
    offset = 0
    while True:
        # Custody checks issue queries on this same session. Fully consume each
        # bounded page before yielding; MARS is deliberately disabled. The caller
        # holds a single snapshot and the complete primary key fixes page order.
        with closing(connection.cursor()) as cursor:
            cursor.execute(statement, offset)
            page = tuple(tuple(values) for values in cursor)
        yield from page
        if len(page) < 32:
            return
        offset += len(page)


class SQLServerSnapshot:
    def __init__(
        self,
        owner,
        connection,
        transactions,
        history,
        revision,
        deadline,
        *,
        migrations=None,
        expected_profile=None,
        admission_migration_digest=None,
    ):
        self._owner, self._connection, self._transactions = owner, connection, transactions
        self.history, self.revision = history, revision
        self._migrations, self._expected_profile = migrations, expected_profile
        self._admission_migration_digest = admission_migration_digest
        self._deadline, self._thread, self._closed = deadline, get_ident(), False

    def require_open(self):
        self._owner._require_open()
        if self._closed or self._thread != get_ident() or time.monotonic() >= self._deadline:
            raise CoreStorageUnavailable("SQLServer snapshot custody is unavailable.")
        self._transactions.require_readable(self._connection)

    def require_active(self):
        self.require_open()

    def catalog(self):
        self.require_open()
        return require_catalog(
            self._connection, migrations=self._migrations, expected_profile=self._expected_profile
        )

    def fingerprint(self):
        self.require_open()
        SQLServerHistoryReader(self._connection, self._transactions).require_current(self.history)
        if self.revision is not None:
            require_selected_revision(
                self._connection,
                self.revision,
                transactions=self._transactions,
                migrations=self._migrations,
                admission_migration_digest=self._admission_migration_digest,
            )
        catalog = self.catalog()
        sequences = sequence_states(self._connection)
        digest, counts = hashlib.sha256(), []
        for table in sorted(item["table_name"] for item in catalog["tables"]):
            self.require_open()
            columns = [item["column_name"] for item in table_columns(catalog, table)]
            _part(digest, table.encode("ascii"))
            _part(digest, storage_payload_digest(columns).encode("ascii"))
            count = 0
            with context_rows(self._connection, catalog, table) as records:
                for values in records:
                    if count % 32 == 0:
                        self.require_open()
                    _part(digest, b"row")
                    for value in values:
                        _part(digest, _value(value))
                    count += 1
            _part(digest, str(count).encode("ascii"))
            counts.append((table, count))
        if sequence_states(self._connection) != sequences:
            raise CoreStorageUnavailable("SQLServer sequence changed during excluded capture.")
        head = row(
            self._connection,
            "SELECT TOP (1) id,sequence FROM events ORDER BY sequence DESC",
        )
        allocator = row(
            self._connection, "SELECT event_head FROM core_write_serialization WHERE singleton=1"
        )
        if head is None or allocator is None or head["sequence"] != allocator["event_head"]:
            raise CoreStorageUnavailable("SQLServer event prefix is inconsistent.")
        self.require_open()
        return CoreStorageFingerprint(
            self.history,
            manifest_digest(self._migrations),
            storage_payload_digest(catalog),
            digest.hexdigest(),
            storage_payload_digest(sequences),
            head["id"],
            head["sequence"],
            tuple(counts),
        )

    def close(self):
        self._closed = True


@contextmanager
def context_rows(connection, catalog, table):
    records = table_rows(connection, catalog, table)
    try:
        yield records
    finally:
        records.close()


@contextmanager
def native_snapshot(
    owner,
    connection,
    history,
    revision,
    *,
    timeout=60,
    migrations=None,
    expected_profile=None,
    admission_migration_digest=None,
):
    if type(timeout) is not int or not 1 <= timeout <= 300:
        raise CoreStorageUnavailable("SQLServer snapshot deadline is invalid.")
    owner._require_open()
    transactions = SQLServerUnitOfWork(connection, readonly=True)
    with transactions.read_snapshot():
        snapshot = SQLServerSnapshot(
            owner,
            connection,
            transactions,
            history,
            revision,
            time.monotonic() + timeout,
            migrations=migrations,
            expected_profile=expected_profile,
            admission_migration_digest=admission_migration_digest,
        )
        try:
            yield snapshot
        finally:
            snapshot.close()
