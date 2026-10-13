"""Stopped-node SQLite snapshot inspection and lock custody."""

from __future__ import annotations

import os
import re
import sqlite3
import stat
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from branespace.data_layer.sqlite.runtime.provider_selection import require_selected_revision
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStorageUnavailable

CORE_DATABASE_RELATIVE_PATH = "data/branespace.sqlite3"
PLUGIN_DATABASE_RELATIVE_PATH_PATTERN = re.compile(
    r"data/plugins/([A-Za-z0-9][A-Za-z0-9._-]{0,254})/plugin\.sqlite3"
)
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
class PluginMigrationSnapshotEvidence:
    sequence: int
    migration_path: str
    name: str
    checksum: str
    plugin_id: str
    plugin_version: str
    manifest_digest: str
    applied_at: str


@dataclass(frozen=True, slots=True)
class DatabaseSnapshotEvidence:
    relative_path: str
    kind: str
    plugin_id: str | None
    migration_ledger: tuple[
        CoreMigrationSnapshotEvidence | PluginMigrationSnapshotEvidence,
        ...,
    ]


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
    normalized_durable_paths = tuple(sorted(durable_relative_paths))
    if len(set(normalized_durable_paths)) != len(normalized_durable_paths):
        raise NodeSnapshotDatabaseError("durable database inventory contains duplicates.")
    durable = tuple(
        (relative_path, _durable_database_path(home, relative_path))
        for relative_path in normalized_durable_paths
    )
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
    evidence: list[DatabaseSnapshotEvidence] = []
    expected_plugin_paths: tuple[str, ...] | None = None
    try:
        for relative_path, path in durable:
            connection = _acquire_exclusive_lock(path)
            connections.append(connection)
            _require_integrity(connection)
            evidence.append(_database_evidence(connection, relative_path))
            if relative_path == CORE_DATABASE_RELATIVE_PATH:
                require_selected_revision(connection, core_revision)
                expected_plugin_paths = _expected_plugin_database_paths(connection)
                missing = frozenset(expected_plugin_paths) - frozenset(normalized_durable_paths)
                if missing:
                    raise NodeSnapshotDatabaseError(
                        "an expected plugin-private database is missing."
                    )
        if expected_plugin_paths is None:
            raise NodeSnapshotDatabaseError("Core database snapshot evidence is missing.")
        for path in coordination:
            connection = _acquire_exclusive_lock(path)
            connections.append(connection)
            _require_integrity(connection)
        yield HeldNodeSnapshotDatabases(
            evidence=tuple(sorted(evidence, key=lambda item: item.relative_path)),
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
    normalized_durable_paths = tuple(sorted(durable_relative_paths))
    if len(set(normalized_durable_paths)) != len(normalized_durable_paths):
        raise NodeSnapshotDatabaseError("durable database inventory contains duplicates.")
    evidence: list[DatabaseSnapshotEvidence] = []
    expected_plugin_paths: tuple[str, ...] | None = None
    for relative_path in normalized_durable_paths:
        path = _durable_database_path(root, relative_path)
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
            evidence.append(_database_evidence(connection, relative_path))
            if relative_path == CORE_DATABASE_RELATIVE_PATH:
                require_selected_revision(connection, core_revision)
                expected_plugin_paths = _expected_plugin_database_paths(connection)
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
    if expected_plugin_paths is None:
        raise NodeSnapshotDatabaseError("Core database snapshot evidence is missing.")
    missing = frozenset(expected_plugin_paths) - frozenset(normalized_durable_paths)
    if missing:
        raise NodeSnapshotDatabaseError("an expected plugin-private database is missing.")
    return tuple(sorted(evidence, key=lambda item: item.relative_path))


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


def _database_evidence(
    connection: sqlite3.Connection,
    relative_path: str,
) -> DatabaseSnapshotEvidence:
    if relative_path == CORE_DATABASE_RELATIVE_PATH:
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
            relative_path=relative_path,
            kind="core",
            plugin_id=None,
            migration_ledger=ledger,
        )

    match = PLUGIN_DATABASE_RELATIVE_PATH_PATTERN.fullmatch(relative_path)
    if match is None:
        raise NodeSnapshotDatabaseError("snapshot database path is unclassified.")
    plugin_id = match.group(1)
    rows = connection.execute(
        """SELECT sequence, migration_path, name, checksum, plugin_id,
        plugin_version, manifest_digest, applied_at
        FROM branespace_plugin_migrations ORDER BY sequence"""
    ).fetchall()
    ledger = tuple(
        PluginMigrationSnapshotEvidence(
            sequence=_required_positive_integer(row["sequence"]),
            migration_path=_required_string(row["migration_path"]),
            name=_required_string(row["name"]),
            checksum=_required_string(row["checksum"]),
            plugin_id=_required_string(row["plugin_id"]),
            plugin_version=_required_string(row["plugin_version"]),
            manifest_digest=_required_string(row["manifest_digest"]),
            applied_at=_required_string(row["applied_at"]),
        )
        for row in rows
    )
    if not ledger or any(row.plugin_id != plugin_id for row in ledger):
        raise NodeSnapshotDatabaseError("plugin migration ownership is invalid.")
    return DatabaseSnapshotEvidence(
        relative_path=relative_path,
        kind="plugin",
        plugin_id=plugin_id,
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


def _expected_plugin_database_paths(connection: sqlite3.Connection) -> tuple[str, ...]:
    rows = connection.execute(
        """SELECT DISTINCT json_extract(payload_json, '$.plugin_id') AS plugin_id
        FROM events
        WHERE event_type = 'kernel.plugin.migration.succeeded'
          AND source = 'kernel.plugins'
        ORDER BY plugin_id"""
    ).fetchall()
    paths = []
    for row in rows:
        plugin_id = _required_string(row["plugin_id"])
        candidate = f"data/plugins/{plugin_id}/plugin.sqlite3"
        match = PLUGIN_DATABASE_RELATIVE_PATH_PATTERN.fullmatch(candidate)
        if match is None or match.group(1) != plugin_id:
            raise NodeSnapshotDatabaseError("expected plugin database identity is invalid.")
        paths.append(candidate)
    return tuple(paths)


def _durable_database_path(root: Path, relative_path: str) -> Path:
    if relative_path != CORE_DATABASE_RELATIVE_PATH:
        match = PLUGIN_DATABASE_RELATIVE_PATH_PATTERN.fullmatch(relative_path)
        if match is None:
            raise NodeSnapshotDatabaseError("durable database path is unclassified.")
    pure = PurePosixPath(relative_path)
    path = root.joinpath(*pure.parts)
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


def _required_positive_integer(value: object) -> int:
    if type(value) is not int or value < 1:
        raise NodeSnapshotDatabaseError("database migration sequence is invalid.")
    return value
