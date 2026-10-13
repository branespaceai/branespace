"""Operator-owned lifecycle journal, separate from application schema history."""

import hashlib
import sqlite3

SCHEMA = """
CREATE TABLE managed_namespace_history (
    revision INTEGER PRIMARY KEY,
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    generation INTEGER NOT NULL CHECK (generation >= 0),
    phase TEXT NOT NULL CHECK (phase IN ('ready','draining','migrating','recovery')),
    schema_checksum TEXT NOT NULL
);
CREATE TABLE managed_migration_steps (
    revision INTEGER PRIMARY KEY,
    step_id TEXT NOT NULL,
    checksum TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('started','applied'))
);
CREATE TRIGGER managed_history_no_update BEFORE UPDATE ON managed_namespace_history
BEGIN SELECT RAISE(ABORT, 'managed history is append-only'); END;
CREATE TRIGGER managed_history_no_delete BEFORE DELETE ON managed_namespace_history
BEGIN SELECT RAISE(ABORT, 'managed history is append-only'); END;
CREATE TRIGGER managed_steps_no_update BEFORE UPDATE ON managed_migration_steps
BEGIN SELECT RAISE(ABORT, 'managed steps are append-only'); END;
CREATE TRIGGER managed_steps_no_delete BEFORE DELETE ON managed_migration_steps
BEGIN SELECT RAISE(ABORT, 'managed steps are append-only'); END;
"""
SCHEMA_CHECKSUM = hashlib.sha256(SCHEMA.encode()).hexdigest()

_DDL = frozenset(
    getattr(sqlite3, name)
    for name in (
        "SQLITE_CREATE_INDEX",
        "SQLITE_CREATE_TABLE",
        "SQLITE_CREATE_TEMP_INDEX",
        "SQLITE_CREATE_TEMP_TABLE",
        "SQLITE_CREATE_TEMP_TRIGGER",
        "SQLITE_CREATE_TEMP_VIEW",
        "SQLITE_CREATE_TRIGGER",
        "SQLITE_CREATE_VIEW",
        "SQLITE_DROP_INDEX",
        "SQLITE_DROP_TABLE",
        "SQLITE_DROP_TEMP_INDEX",
        "SQLITE_DROP_TEMP_TABLE",
        "SQLITE_DROP_TEMP_TRIGGER",
        "SQLITE_DROP_TEMP_VIEW",
        "SQLITE_DROP_TRIGGER",
        "SQLITE_DROP_VIEW",
        "SQLITE_ALTER_TABLE",
        "SQLITE_REINDEX",
        "SQLITE_ANALYZE",
        "SQLITE_CREATE_VTABLE",
        "SQLITE_DROP_VTABLE",
        "SQLITE_ATTACH",
        "SQLITE_DETACH",
    )
)


def runtime_authorizer(action, first, second, database, source):
    """Trusted same-user connection restriction, not an OS security boundary."""
    if action in _DDL:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_PRAGMA and first not in ("busy_timeout", "database_list"):
        return sqlite3.SQLITE_DENY
    if action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ) and first in ("managed_namespace_history", "managed_migration_steps", "kernel_migrations"):
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK
