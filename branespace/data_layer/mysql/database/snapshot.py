"""Bounded MySQL native snapshots and exact Core row/sequence fingerprints."""

import hashlib
import math
import time
from contextlib import contextmanager
from decimal import Decimal
from threading import get_ident

from branespace.data_layer.mysql.database.catalog import (
    identifier,
    require_catalog,
    sequence_states,
)
from branespace.data_layer.mysql.database.migrations import manifest_digest
from branespace.data_layer.mysql.database.statements import row, rows
from branespace.data_layer.mysql.runtime.history import MySQLHistoryReader
from branespace.data_layer.mysql.runtime.provider_selection import require_selected_revision
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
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
    raise CoreStorageUnavailable("MySQL snapshot contains an unsupported value.")


def table_columns(catalog, table):
    return tuple(
        sorted(
            (item for item in catalog["columns"] if item["table_name"] == table),
            key=lambda item: item["column_id"],
        )
    )


def primary_columns(connection, table):
    result = rows(
        connection,
        "SELECT COLUMN_NAME AS column_name FROM information_schema.KEY_COLUMN_USAGE "
        "WHERE TABLE_SCHEMA=DATABASE() AND CONSTRAINT_NAME='PRIMARY' AND TABLE_NAME=%(table_name)s "
        "ORDER BY ORDINAL_POSITION",
        {"table_name": table},
    )
    if not result:
        raise CoreStorageUnavailable("MySQL snapshot table has no deterministic key.")
    return tuple(item["column_name"] for item in result)


def table_rows(connection, catalog, table):
    columns = [item["column_name"] for item in table_columns(catalog, table)]
    order = primary_columns(connection, table)
    positions = tuple(columns.index(name) for name in order)
    select = (
        "SELECT " + ",".join(identifier(name) for name in columns) + " FROM " + identifier(table)
    )
    ordered = " ORDER BY " + ",".join(identifier(name) for name in order) + " LIMIT 32"
    after = None
    while True:
        seek, parameters = "", []
        if after is not None:
            branches = []
            for index, name in enumerate(order):
                equal = [identifier(prior) + "=%s" for prior in order[:index]]
                branches.append("(" + " AND ".join([*equal, identifier(name) + ">%s"]) + ")")
                parameters.extend(after[: index + 1])
            seek = " WHERE " + " OR ".join(branches)
        # A plain PyMySQL cursor buffers every result row. Bounded key pages keep
        # memory independent of table length, with no active streaming result to
        # conflict with the same snapshot's interleaved custody checks.
        with connection.cursor() as cursor:
            cursor.execute(select + seek + ordered, parameters)
            page = cursor.fetchall()
        if not page:
            return
        yield from page
        after = tuple(page[-1][index] for index in positions)


class MySQLSnapshot:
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
        captured_grants=None,
    ):
        self._owner, self._connection, self._transactions = owner, connection, transactions
        self.history, self.revision = history, revision
        self._migrations, self._expected_profile = migrations, expected_profile
        self._admission_migration_digest, self._captured_grants = (
            admission_migration_digest,
            captured_grants,
        )
        self._deadline, self._thread, self._closed = deadline, get_ident(), False

    def require_open(self):
        self._owner._require_open()
        if self._closed or self._thread != get_ident() or time.monotonic() >= self._deadline:
            raise CoreStorageUnavailable("MySQL snapshot custody is unavailable.")
        self._transactions.require_readable(self._connection)

    def require_active(self):
        self.require_open()

    def catalog(self):
        return require_catalog(
            self._connection,
            transactions=self._transactions,
            runtime=self._owner._namespace._runtime,
            migrations=self._migrations,
            expected_profile=self._expected_profile,
            captured_grants=self._captured_grants,
        )

    def fingerprint(self):
        self.require_open()
        MySQLHistoryReader(self._connection, self._transactions).require_current(self.history)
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
            raise CoreStorageUnavailable("MySQL sequence changed during excluded capture.")
        head = row(
            self._connection,
            "SELECT id,sequence FROM events ORDER BY sequence DESC LIMIT 1",
        )
        allocator = row(
            self._connection, "SELECT event_head FROM core_write_serialization WHERE singleton=1"
        )
        if head is None or allocator is None or head["sequence"] != allocator["event_head"]:
            raise CoreStorageUnavailable("MySQL event prefix is inconsistent.")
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
    captured_grants=None,
):
    if type(timeout) is not int or not 1 <= timeout <= 300:
        raise CoreStorageUnavailable("MySQL snapshot deadline is invalid.")
    owner._require_open()
    transactions = MySQLUnitOfWork(connection, readonly=True)
    with transactions.read_snapshot():
        snapshot = MySQLSnapshot(
            owner,
            connection,
            transactions,
            history,
            revision,
            time.monotonic() + timeout,
            migrations=migrations,
            expected_profile=expected_profile,
            admission_migration_digest=admission_migration_digest,
            captured_grants=captured_grants,
        )
        try:
            yield snapshot
        finally:
            snapshot.close()
