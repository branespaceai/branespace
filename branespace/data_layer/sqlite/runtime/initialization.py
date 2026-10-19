"""SQLite bootstrap custody and canonical confirmation; never adopts foreign data."""

import hashlib
import os
import stat
from contextlib import closing, nullcontext
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    applied_migrations,
    connect_database,
    connect_readonly_database,
    load_migrations,
    migration_compatibility_problem,
    run_migrations,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CORE_STORE_BRANE_TYPE,
    CORE_STORE_EVENT_SOURCE,
    CORE_STORE_INITIALIZED_EVENT,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.services.branes.identity_facts import require_brane_fact
from branespace.kernel.services.runtime.storage_identity import publish_storage_identity

_HEADER = "core_bootstrap_receipt"
_HEADER_SQL = (
    "CREATE TABLE core_bootstrap_receipt (singleton INTEGER PRIMARY KEY CHECK(singleton = 1), "
    "store_id TEXT NOT NULL, history_id TEXT NOT NULL, initialization_id TEXT NOT NULL, "
    "bootstrap_digest TEXT NOT NULL, schema_checksum TEXT NOT NULL)",
    "CREATE TRIGGER core_bootstrap_no_update BEFORE UPDATE ON core_bootstrap_receipt "
    "BEGIN SELECT RAISE(ABORT, 'Core bootstrap receipt is immutable'); END",
    "CREATE TRIGGER core_bootstrap_no_delete BEFORE DELETE ON core_bootstrap_receipt "
    "BEGIN SELECT RAISE(ABORT, 'Core bootstrap receipt is immutable'); END",
)
_HEADER_CHECKSUM = hashlib.sha256("\n".join(_HEADER_SQL).encode()).hexdigest()


def read_core_storage_header(connection) -> CoreStoreIdentity:
    """Read adapter custody inside the caller's already admitted snapshot."""
    rows = connection.execute("SELECT * FROM core_bootstrap_receipt LIMIT 2").fetchall()
    row = None if len(rows) != 1 else rows[0]
    if row is None or row["singleton"] != 1 or row["schema_checksum"] != _HEADER_CHECKSUM:
        raise CoreStorageUnavailable("Core namespace identity is unavailable.")
    identity = CoreStoreIdentity(
        row["store_id"], row["history_id"], row["initialization_id"], row["bootstrap_digest"]
    )
    return identity


def read_core_store_identity(connection) -> CoreStoreIdentity:
    identity = read_core_storage_header(connection)
    SQLiteCoreStorageBootstrap._require_canonical_identity(connection, identity)
    return identity


def require_core_store_identity(connection, expected: CoreStoreIdentity) -> None:
    try:
        actual = read_core_store_identity(connection)
    except ValueError:
        raise CoreStorageUnavailable("Selected Core namespace provenance is invalid.") from None
    if actual != expected:
        raise CoreStorageUnavailable("Selected Core namespace differs from its admitted identity.")


class SQLiteCoreStorageBootstrap:
    def __init__(self, path: Path):
        self.path = path

    def _require_file(self, *, allow_missing=False):
        try:
            status = self.path.lstat()
        except FileNotFoundError:
            if allow_missing:
                return
            raise CoreStorageUnavailable(
                "Selected Core store is missing; recovery is required."
            ) from None
        if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1:
            raise CoreStorageUnavailable("Selected Core store must be a direct single-link file.")

    def initialize(self, identity: CoreStoreIdentity) -> int:
        self._require_file(allow_missing=True)
        with self._initialization_file(), closing(connect_database(self.path)) as connection:
            self._require_file()
            transactions = SQLiteUnitOfWork(connection)
            # Claim and emptiness check share database write exclusion. A retry
            # can resume only this exact acknowledged initialization intention.
            with transactions.transaction():
                names = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' "
                        "AND name NOT LIKE 'sqlite_%'"
                    )
                }
                if _HEADER not in names:
                    if names:
                        raise CoreStorageUnavailable("Selected Core target is not empty or owned.")
                    for statement in _HEADER_SQL:
                        connection.execute(statement)
                    connection.execute(
                        "INSERT INTO core_bootstrap_receipt VALUES (1, ?, ?, ?, ?, ?)",
                        (*identity.to_payload().values(), _HEADER_CHECKSUM),
                    )
                self._require_header(connection, identity)
            applied = run_migrations(connection, load_migrations())
            with transactions.transaction() as scope:
                self._require_header(connection, identity)
                if not self._has_canonical_identity(connection):
                    if connection.execute("SELECT 1 FROM events LIMIT 1").fetchone() is not None:
                        raise CoreStorageUnavailable("Core initialization history is ambiguous.")
                    publish_storage_identity(
                        identity,
                        branes=SQLiteBraneStore(connection),
                        events=SQLiteEventStore(connection),
                        transactions=transactions,
                        scope=scope,
                    )
                self._require_canonical_identity(connection, identity)
        return applied

    def _initialization_file(self):
        if os.name == "nt":
            from branespace.data_layer.native_files.windows import private_database_file

            # SQLite's token-default DACL need not be the private Core profile.
            # Create with explicit custody before SQLite first opens the file.
            return private_database_file(self.path, create=not self.path.exists(), writable=True)
        return nullcontext()

    def require_ready(self, identity: CoreStoreIdentity) -> None:
        self._require_file()
        with (
            closing(connect_readonly_database(self.path)) as connection,
            sqlite_read_snapshot(connection),
        ):
            self._require_header(connection, identity)
            if migration_compatibility_problem(
                applied=applied_migrations(connection), expected=load_migrations()
            ):
                raise CoreStorageUnavailable("Selected Core schema requires explicit maintenance.")
            self._require_canonical_identity(connection, identity)

    @staticmethod
    def _require_header(connection, identity):
        rows = connection.execute("SELECT * FROM core_bootstrap_receipt LIMIT 2").fetchall()
        if len(rows) != 1 or dict(rows[0]) != {
            "singleton": 1,
            **identity.to_payload(),
            "schema_checksum": _HEADER_CHECKSUM,
        }:
            raise CoreStorageUnavailable("Selected Core namespace does not match its boot intent.")

    @staticmethod
    def _has_canonical_identity(connection):
        return (
            connection.execute(
                "SELECT 1 FROM events WHERE event_type = ? LIMIT 1", (CORE_STORE_INITIALIZED_EVENT,)
            ).fetchone()
            is not None
        )

    @staticmethod
    def _require_canonical_identity(connection, identity):
        rows = connection.execute(
            "SELECT id FROM events WHERE event_type = ? LIMIT 2", (CORE_STORE_INITIALIZED_EVENT,)
        ).fetchall()
        if len(rows) != 1:
            raise CoreStorageUnavailable("Core initialization confirmation is unavailable.")
        events = SQLiteEventStore(connection)
        event = events.get_event(rows[0]["id"])
        if (
            event.source != CORE_STORE_EVENT_SOURCE
            or event.actor_id != "local.node.operator"
            or event.payload != identity.to_payload()
        ):
            raise CoreStorageUnavailable(
                "Core initialization confirmation contradicts its binding."
            )
        branes = SQLiteBraneStore(connection)
        brane = branes.get_brane(identity.store_id)
        creation = None if brane is None else events.get_event(brane.source_event_id)
        require_brane_fact(brane, creation, brane_type=CORE_STORE_BRANE_TYPE)
        if creation.actor_id != "local.node.operator":
            raise CoreStorageUnavailable("Core store creation has invalid operator provenance.")
        if creation.sequence >= event.sequence:
            raise CoreStorageUnavailable("Core initialization confirmation precedes its store.")
