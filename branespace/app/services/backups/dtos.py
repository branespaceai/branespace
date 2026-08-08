from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class NodeSnapshotError(RuntimeError):
    """Raised when an offline node snapshot cannot be trusted."""


@dataclass(frozen=True, slots=True)
class SnapshotDirectoryEntry:
    path: str
    mode: int


@dataclass(frozen=True, slots=True)
class SnapshotFileEntry:
    path: str
    size_bytes: int
    mode: int
    sha256: str


@dataclass(frozen=True, slots=True)
class SnapshotDatabaseEntry:
    path: str
    kind: str
    plugin_id: str | None
    migration_ledger: tuple[dict[str, object], ...]


@dataclass(frozen=True, slots=True)
class NodeSnapshotInspection:
    snapshot_path: Path
    created_at_utc: str
    core_version: str
    compatibility_lock_sha256: str | None
    directories: tuple[SnapshotDirectoryEntry, ...]
    files: tuple[SnapshotFileEntry, ...]
    databases: tuple[SnapshotDatabaseEntry, ...]

    @property
    def total_bytes(self) -> int:
        return sum(entry.size_bytes for entry in self.files)


@dataclass(frozen=True, slots=True)
class NodeSnapshotCreationResult:
    snapshot_path: Path
    file_count: int
    database_count: int
    total_bytes: int


@dataclass(frozen=True, slots=True)
class NodeSnapshotRestoreResult:
    home_path: Path
    file_count: int
    database_count: int
    total_bytes: int
