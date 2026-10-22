"""Bounded Oracle native snapshots and exact Core row/sequence fingerprints."""

import hashlib
import math
import struct
import time
from array import array
from contextlib import contextmanager
from decimal import Decimal
from threading import get_ident

from branespace.data_layer.oracle.database.catalog import (
    identifier,
    require_catalog,
    sequence_states,
    vector_dimensions,
)
from branespace.data_layer.oracle.database.migrations import manifest_digest
from branespace.data_layer.oracle.database.statements import _raw_json_text, row, rows
from branespace.data_layer.oracle.runtime.history import OracleHistoryReader
from branespace.data_layer.oracle.runtime.provider_selection import require_selected_revision
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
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
    if (
        type(value) is array
        and value.typecode == "f"
        and value.itemsize == 4
        and 1 <= len(value) <= 8192
        and all(math.isfinite(item) for item in value)
    ):
        # A fixed endian float32 encoding retains exact component bits,
        # including signed zero, without converting vectors to decimal JSON.
        return b"V" + struct.pack(f"<{len(value)}f", *value).hex().encode("ascii")
    raise CoreStorageUnavailable("Oracle snapshot contains an unsupported value.")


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
        (
            "SELECT c.column_name FROM user_cons_columns c JOIN user_constraints k ON "
            "k.constraint_name=c.constraint_name WHERE k.constraint_type='P' AND "
            "k.table_name=:table_name ORDER BY c.position"
        ),
        {"table_name": table},
    )
    if not result:
        raise CoreStorageUnavailable("Oracle snapshot table has no deterministic key.")
    return tuple(item["column_name"] for item in result)


def table_rows(connection, catalog, table):
    columns = table_columns(catalog, table)
    order = primary_columns(connection, table)
    clobs = tuple(index for index, column in enumerate(columns) if column["data_type"] == "CLOB")
    with connection.cursor() as cursor:
        cursor.arraysize = 32
        cursor.outputtypehandler = _raw_json_text
        cursor.execute(
            "SELECT "
            + ",".join(identifier(c["column_name"]) for c in columns)
            + "".join(
                ",DBMS_LOB.GETLENGTH(" + identifier(columns[index]["column_name"]) + ")"
                for index in clobs
            )
            + " FROM "
            + identifier(table)
            + " ORDER BY "
            + ",".join(identifier(c) for c in order),
            fetch_lobs=False,
            fetch_decimals=True,
        )
        for native in cursor:
            values = list(native[: len(columns)])
            for index, length in zip(clobs, native[len(columns) :], strict=True):
                if values[index] is None and length == 0:
                    values[index] = ""
            for column, value in zip(columns, values, strict=True):
                if column["data_type"] == "VECTOR":
                    dimensions = vector_dimensions(column)
                    if value is not None and (
                        type(value) is not array
                        or value.typecode != "f"
                        or value.itemsize != 4
                        or (dimensions is not None and len(value) != dimensions)
                    ):
                        raise CoreStorageUnavailable("Oracle snapshot vector type differs.")
                    _value(value)
            # NUMBER has no binary rounding; retain integral values as integers
            # and fractional values as exact Decimals. BINARY_DOUBLE stays float.
            yield tuple(
                int(value)
                if column["data_type"] == "NUMBER" and value is not None and value == int(value)
                else value
                for column, value in zip(columns, values, strict=True)
            )


class OracleSnapshot:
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
            raise CoreStorageUnavailable("Oracle snapshot custody is unavailable.")
        self._transactions.require_readable(self._connection)

    def require_active(self):
        self.require_open()

    def catalog(self):
        self.require_open()
        return require_catalog(
            self._connection,
            transactions=self._transactions,
            migrations=self._migrations,
            expected_profile=self._expected_profile,
            captured_grants=self._captured_grants,
        )

    def fingerprint(self):
        self.require_open()
        OracleHistoryReader(self._connection, self._transactions).require_current(self.history)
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
            raise CoreStorageUnavailable("Oracle sequence changed during excluded capture.")
        head = row(
            self._connection,
            "SELECT id,sequence FROM events ORDER BY sequence DESC FETCH FIRST 1 ROW ONLY",
        )
        allocator = row(
            self._connection, "SELECT event_head FROM core_write_serialization WHERE singleton=1"
        )
        if head is None or allocator is None or head["sequence"] != allocator["event_head"]:
            raise CoreStorageUnavailable("Oracle event prefix is inconsistent.")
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
        raise CoreStorageUnavailable("Oracle snapshot deadline is invalid.")
    owner._require_open()
    transactions = OracleUnitOfWork(connection, readonly=True)
    with transactions.read_snapshot():
        snapshot = OracleSnapshot(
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
