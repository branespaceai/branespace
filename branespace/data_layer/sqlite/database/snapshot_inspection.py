"""Stopped-node SQLite snapshot inspection and lock custody."""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.sqlite.extensions.domain_records.recovery import RetainedRecordCatalog
from branespace.data_layer.sqlite.runtime.provider_selection import require_selected_revision
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStorageUnavailable

CORE_DATABASE_RELATIVE_PATH = "data/branespace.sqlite3"
_SQLITE_BUSY_TIMEOUT_MS = 0


class NodeSnapshotDatabaseError(RuntimeError):
    """Raised when SQLite snapshot evidence cannot be trusted."""


@dataclass(frozen=True, slots=True)
class CoreMigrationSnapshotEvidence:
    version: str
    name: str
    checksum: str
    applied_at: str


@dataclass(frozen=True, slots=True)
class DatabaseSnapshotEvidence:
    relative_path: str
    kind: str
    plugin_id: str | None
    migration_ledger: tuple[CoreMigrationSnapshotEvidence, ...]


@dataclass(slots=True)
class HeldNodeSnapshotDatabases:
    evidence: tuple[DatabaseSnapshotEvidence, ...]


@contextmanager
def hold_stopped_node_databases(
    *,
    app_home: Path,
    core_revision: CoreStorageRevision,
    durable_relative_paths: Sequence[str],
    coordination_database_paths: Sequence[Path],
) -> Iterator[HeldNodeSnapshotDatabases]:
    """Hold exclusive DELETE-journal locks until the caller finishes copying."""

    home = _require_canonical_directory(app_home, "Branespace home is not canonical.")
    core_path = _selected_database_path(home, durable_relative_paths)
    coordination = tuple(
        sorted(
            (
                _require_descendant_file(
                    home / "runs" / "coordination",
                    path,
                    message="coordination database path is invalid.",
                )
                for path in coordination_database_paths
            ),
            key=str,
        )
    )
    connections: list[sqlite3.Connection] = []
    try:
        connection = _acquire_exclusive_lock(core_path)
        connections.append(connection)
        _require_integrity(connection)
        require_selected_revision(connection, core_revision)
        _require_single_store_history(connection)
        RetainedRecordCatalog(connection).inspect()
        evidence = _database_evidence(connection)
        for path in coordination:
            connection = _acquire_exclusive_lock(path)
            connections.append(connection)
            _require_integrity(connection)
        yield HeldNodeSnapshotDatabases(
            evidence=(evidence,),
        )
    except NodeSnapshotDatabaseError:
        raise
    except (OSError, sqlite3.Error, CoreStorageUnavailable, ValueError) as exc:
        raise NodeSnapshotDatabaseError(
            "database custody could not prove stopped-node exclusivity."
        ) from exc
    finally:
        for connection in reversed(connections):
            with suppress(sqlite3.Error):
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
            with suppress(sqlite3.Error):
                connection.close()


def inspect_snapshot_databases(
    *,
    payload_root: Path,
    core_revision: CoreStorageRevision,
    durable_relative_paths: Sequence[str],
) -> tuple[DatabaseSnapshotEvidence, ...]:
    """Read integrity and migration evidence from inert snapshot database copies."""

    root = _require_canonical_directory(payload_root, "snapshot payload is not canonical.")
    path = _selected_database_path(root, durable_relative_paths)
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(
            f"{path.as_uri()}?mode=ro",
            uri=True,
            isolation_level=None,
            timeout=_SQLITE_BUSY_TIMEOUT_MS,
        )
        connection.row_factory = sqlite3.Row
        _require_delete_journal_mode(connection)
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        _require_integrity(connection)
        require_selected_revision(connection, core_revision)
        _require_single_store_history(connection)
        RetainedRecordCatalog(connection).inspect()
        return (_database_evidence(connection),)
    except NodeSnapshotDatabaseError:
        raise
    except (OSError, sqlite3.Error, CoreStorageUnavailable, ValueError) as exc:
        raise NodeSnapshotDatabaseError("snapshot SQLite database is invalid.") from exc
    finally:
        if connection is not None:
            with suppress(sqlite3.Error):
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
            connection.close()


def _acquire_exclusive_lock(path: Path) -> sqlite3.Connection:
    before = _require_regular_single_link(path)
    connection = sqlite3.connect(
        f"{path.as_uri()}?mode=rw",
        uri=True,
        isolation_level=None,
        timeout=_SQLITE_BUSY_TIMEOUT_MS,
    )
    try:
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout = {_SQLITE_BUSY_TIMEOUT_MS}")
        connection.execute("PRAGMA foreign_keys = ON")
        _require_delete_journal_mode(connection)
        connection.execute("BEGIN EXCLUSIVE")
        connection.execute("PRAGMA query_only = ON")
        if not connection.in_transaction or _file_identity(path.lstat()) != _file_identity(before):
            raise NodeSnapshotDatabaseError("database identity changed while acquiring its lock.")
        return connection
    except BaseException:
        with suppress(sqlite3.Error):
            if connection.in_transaction:
                connection.execute("ROLLBACK")
        connection.close()
        raise


def _database_evidence(connection: sqlite3.Connection) -> DatabaseSnapshotEvidence:
    rows = connection.execute(
        "SELECT version, name, checksum, applied_at FROM kernel_migrations ORDER BY version"
    ).fetchall()
    ledger = tuple(
        CoreMigrationSnapshotEvidence(
            version=_required_string(row["version"]),
            name=_required_string(row["name"]),
            checksum=_required_string(row["checksum"]),
            applied_at=_required_string(row["applied_at"]),
        )
        for row in rows
    )
    if not ledger:
        raise NodeSnapshotDatabaseError("Core database has no migration ledger.")
    return DatabaseSnapshotEvidence(
        relative_path=CORE_DATABASE_RELATIVE_PATH,
        kind="core",
        plugin_id=None,
        migration_ledger=ledger,
    )


def _require_integrity(connection: sqlite3.Connection) -> None:
    quick_check = tuple(tuple(row) for row in connection.execute("PRAGMA quick_check").fetchall())
    if quick_check != (("ok",),):
        raise NodeSnapshotDatabaseError("SQLite quick_check failed.")
    if connection.execute("PRAGMA foreign_key_check").fetchall():
        raise NodeSnapshotDatabaseError("SQLite foreign_key_check failed.")


def _require_delete_journal_mode(connection: sqlite3.Connection) -> None:
    journal_row = connection.execute("PRAGMA journal_mode").fetchone()
    if journal_row is None or str(journal_row[0]).strip().upper() != "DELETE":
        raise NodeSnapshotDatabaseError("snapshot requires SQLite DELETE journal mode.")


def _require_single_store_history(connection: sqlite3.Connection) -> None:
    # An absent old plugin DB is data loss, not proof that this is a single-store home.
    row = connection.execute(
        """SELECT 1 FROM events
        WHERE event_type = 'kernel.plugin.migration.succeeded'
          AND source = 'kernel.plugins' LIMIT 1"""
    ).fetchone()
    if row is not None:
        raise NodeSnapshotDatabaseError("legacy split-store history cannot be snapshotted.")


def _selected_database_path(root: Path, relative_paths: Sequence[str]) -> Path:
    if tuple(relative_paths) != (CORE_DATABASE_RELATIVE_PATH,):
        raise NodeSnapshotDatabaseError("snapshot requires the single selected Core database.")
    path = root / CORE_DATABASE_RELATIVE_PATH
    return _require_descendant_file(root, path, message="durable database path is unsafe.")


def _require_descendant_file(root: Path, path: Path, *, message: str) -> Path:
    try:
        resolved_root = root.resolve(strict=True)
        selected = Path(path)
        if not selected.is_absolute():
            selected = selected.absolute()
        if selected.resolve(strict=True) != selected or not selected.is_relative_to(resolved_root):
            raise NodeSnapshotDatabaseError(message)
        _require_regular_single_link(selected)
        return selected
    except NodeSnapshotDatabaseError:
        raise
    except (OSError, RuntimeError) as exc:
        raise NodeSnapshotDatabaseError(message) from exc


def _require_canonical_directory(path: Path, message: str) -> Path:
    selected = Path(path)
    if not selected.is_absolute():
        selected = selected.absolute()
    try:
        status = selected.lstat()
        if selected.resolve(strict=True) != selected or not stat.S_ISDIR(status.st_mode):
            raise NodeSnapshotDatabaseError(message)
        return selected
    except NodeSnapshotDatabaseError:
        raise
    except (OSError, RuntimeError) as exc:
        raise NodeSnapshotDatabaseError(message) from exc


def _require_regular_single_link(path: Path) -> os.stat_result:
    try:
        status = path.lstat()
    except OSError as exc:
        raise NodeSnapshotDatabaseError("database file custody is unavailable.") from exc
    if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1:
        raise NodeSnapshotDatabaseError("database file custody is unsafe.")
    return status


def _file_identity(status: os.stat_result) -> tuple[int, int]:
    return status.st_dev, status.st_ino


def _required_string(value: object) -> str:
    if type(value) is not str or not value or value != value.strip() or "\x00" in value:
        raise NodeSnapshotDatabaseError("database migration metadata is invalid.")
    return value
