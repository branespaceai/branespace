"""Native snapshot fingerprints under an owned namespace exclusion and one snapshot."""

import hashlib
import math
import struct
import time
from contextlib import contextmanager
from decimal import Decimal
from threading import get_ident
from uuid import uuid4

from psycopg import sql
from psycopg.pq import TransactionStatus

from branespace.data_layer.postgresql.database.catalog import require_catalog
from branespace.data_layer.postgresql.database.migrations import manifest_digest
from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryReader
from branespace.data_layer.postgresql.runtime.provider_selection import require_selected_revision
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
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
    if type(value) is bool:
        return b"B1" if value else b"B0"
    if type(value) is int:
        return b"I" + str(value).encode("ascii")
    if type(value) is bytes:
        return b"X" + value.hex().encode("ascii")
    if type(value) is str:
        return b"S" + value.encode("utf-8")
    if (
        type(value) is list
        and 1 <= len(value) <= 2000
        and all(type(x) is float and math.isfinite(x) for x in value)
    ):
        return b"V" + struct.pack("<" + str(len(value)) + "f", *value).hex().encode("ascii")
    if type(value) is Decimal and value.is_finite():
        return b"D" + str(value).encode("ascii")
    if type(value) is float and math.isfinite(value):
        return b"F" + value.hex().encode("ascii")
    raise CoreStorageUnavailable("Native snapshot contains an unsupported value.")


class PostgreSQLSnapshot:
    """Lifetime-bound view; the owner retains all native exclusion locks."""

    def __init__(
        self,
        owner,
        connection,
        history,
        revision,
        deadline,
        *,
        profile="managed",
        migrations=None,
        expected_profile=None,
        admission_migration_digest=None,
    ):
        self._owner, self._connection = owner, connection
        self.history, self.revision = history, revision
        self._deadline, self._thread = deadline, get_ident()
        self._closed = False
        self.profile = profile
        self.migrations, self.expected_profile = migrations, expected_profile
        self._admission_migration_digest = admission_migration_digest

    def require_open(self):
        self._owner._require_open()
        if (
            self._closed
            or self._thread != get_ident()
            or time.monotonic() >= self._deadline
            or self._connection.info.transaction_status != TransactionStatus.INTRANS
        ):
            raise CoreStorageUnavailable("Native snapshot custody is unavailable.")

    def require_active(self):
        self.require_open()

    def export_snapshot(self):
        self.require_open()
        return self._connection.execute("SELECT pg_export_snapshot() AS snapshot").fetchone()[
            "snapshot"
        ]

    def _sequence_states(self, catalog):
        values = []
        for sequence in catalog["sequences"]:
            self.require_open()
            row = self._connection.execute(
                sql.SQL("SELECT last_value, is_called FROM {}").format(
                    sql.Identifier(sequence["name"])
                )
            ).fetchone()
            if type(row["last_value"]) is not int or type(row["is_called"]) is not bool:
                raise CoreStorageUnavailable("Native sequence state is invalid.")
            values.append((sequence["name"], row["last_value"], row["is_called"]))
        return values

    def fingerprint(self):
        self.require_open()
        PostgreSQLHistoryReader(
            self._connection, PostgreSQLUnitOfWork(self._connection)
        ).require_current(self.history)
        if self.revision is not None:
            require_selected_revision(
                self._connection,
                self.revision,
                migrations=self.migrations,
                admission_migration_digest=self._admission_migration_digest,
            )
        catalog = require_catalog(
            self._connection,
            profile=self.profile,
            migrations=self.migrations,
            expected_profile=self.expected_profile,
        )
        sequences = self._sequence_states(catalog)
        tables = sorted(row["name"] for row in catalog["relations"] if row["kind"] == "r")
        rows_digest = hashlib.sha256()
        counts = []
        for table in tables:
            self.require_open()
            columns = [row["name"] for row in catalog["columns"] if row["table_name"] == table]
            primary = self._connection.execute(
                "SELECT a.attname AS name FROM pg_index i "
                "JOIN pg_class c ON c.oid=i.indrelid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY k(attnum,position) "
                "JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=k.attnum "
                "WHERE n.nspname=current_schema() AND c.relname=%s AND i.indisprimary "
                "ORDER BY k.position",
                (table,),
            ).fetchall()
            if not primary:
                raise CoreStorageUnavailable("Native snapshot table has no deterministic key.")
            _part(rows_digest, table.encode())
            _part(rows_digest, storage_payload_digest(columns).encode())
            count = 0
            with self._connection.cursor(name="snapshot_" + uuid4().hex) as cursor:
                cursor.execute(
                    sql.SQL("SELECT {} FROM {} ORDER BY {}").format(
                        sql.SQL(",").join(
                            sql.SQL("{}::real[] AS {}").format(
                                sql.Identifier(column), sql.Identifier(column)
                            )
                            if column == "vector_data"
                            and any(
                                obj["table"] == table and obj["present"]
                                for obj in catalog.get("native_vectors", ())
                            )
                            else sql.Identifier(column)
                            for column in columns
                        ),
                        sql.Identifier(table),
                        sql.SQL(",").join(sql.Identifier(row["name"]) for row in primary),
                    )
                )
                for row in cursor:
                    if count % 256 == 0:
                        self.require_open()
                    _part(rows_digest, b"row")
                    for column in columns:
                        _part(rows_digest, _value(row[column]))
                    count += 1
            _part(rows_digest, str(count).encode("ascii"))
            counts.append((table, count))
        if self._sequence_states(catalog) != sequences:
            raise CoreStorageUnavailable("Native sequence changed during its excluded snapshot.")
        head = self._connection.execute(
            "SELECT id,sequence FROM events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        allocator = self._connection.execute(
            "SELECT event_head FROM core_write_serialization WHERE singleton=1"
        ).fetchone()
        if head is None or allocator is None or head["sequence"] != allocator["event_head"]:
            raise CoreStorageUnavailable("Native event prefix is inconsistent.")
        self.require_open()
        return CoreStorageFingerprint(
            self.history,
            manifest_digest(self.migrations),
            storage_payload_digest(catalog),
            rows_digest.hexdigest(),
            storage_payload_digest(sequences),
            head["id"],
            head["sequence"],
            tuple(counts),
        )

    def close(self):
        self._closed = True


@contextmanager
def native_snapshot(
    owner,
    connection,
    history,
    revision,
    *,
    timeout=60,
    profile="managed",
    migrations=None,
    expected_profile=None,
    admission_migration_digest=None,
):
    if type(timeout) is not int or not 1 <= timeout <= 300:
        raise CoreStorageUnavailable("Native snapshot deadline is invalid.")
    owner._require_open()
    # libpq's normal 10s idle transaction bound is too short while pg_dump owns
    # a bounded exported-snapshot read. The local deadline and owning context
    # remain responsible for the complete child/snapshot lifetime.
    deadline = time.monotonic() + timeout
    with postgresql_read_snapshot(connection):
        connection.execute(
            sql.SQL("SET LOCAL idle_in_transaction_session_timeout = {}").format(
                sql.Literal(timeout * 1000)
            )
        )
        snapshot = PostgreSQLSnapshot(
            owner,
            connection,
            history,
            revision,
            deadline,
            profile=profile,
            migrations=migrations,
            expected_profile=expected_profile,
            admission_migration_digest=admission_migration_digest,
        )
        try:
            yield snapshot
        finally:
            snapshot.close()
