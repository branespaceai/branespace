from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from branespace.app.services.backups.admission import snapshot_storage_revision
from branespace.app.services.backups.dtos import (
    NodeSnapshotError,
    NodeSnapshotInspection,
    SnapshotDatabaseEntry,
    SnapshotDirectoryEntry,
    SnapshotFileEntry,
)
from branespace.app.services.backups.results import (
    EXCLUDED_HOME_ROOTS,
    INCLUDED_HOME_ROOTS,
    MAX_INVENTORY_ENTRIES,
    MAX_MANIFEST_BYTES,
    RECREATED_EMPTY_HOME_ROOTS,
    REQUIRED_INCLUDED_HOME_ROOTS,
    SNAPSHOT_MANIFEST_MODE,
    SNAPSHOT_MANIFEST_NAME,
    SNAPSHOT_PAYLOAD_NAME,
    SNAPSHOT_ROOT_MODE,
)
from branespace.app.services.backups.results import (
    parse_manifest as _parse_manifest,
)
from branespace.data_layer.sqlite.database.snapshot_inspection import (
    CORE_DATABASE_RELATIVE_PATH,
    PLUGIN_DATABASE_RELATIVE_PATH_PATTERN,
    CoreMigrationSnapshotEvidence,
    DatabaseSnapshotEvidence,
    NodeSnapshotDatabaseError,
    PluginMigrationSnapshotEvidence,
    hold_stopped_node_databases,
    inspect_snapshot_databases,
)

_CORE_DATABASE_PATH = CORE_DATABASE_RELATIVE_PATH
_PLUGIN_DATABASE_PATTERN = PLUGIN_DATABASE_RELATIVE_PATH_PATTERN
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_SQLITE_SIDECAR_SUFFIXES = ("-journal", "-shm", "-wal")
_READ_CHUNK_BYTES = 1_048_576
_MAX_RELATIVE_PATH_BYTES = 4096
_MAX_RELATIVE_PATH_DEPTH = 128
# These process-lifecycle roots are recognized only while inspecting a stopped
# source home.  They are deliberately absent from offline snapshot v1's
# included/excluded/recreated manifest policy so existing v1 snapshots retain
# their exact bytes and remain verifiable.  Their owning runtime recreates them
# lazily when they are next needed.
_SOURCE_ONLY_OPTIONAL_HOME_ROOTS = ("agent-session-workspaces",)


@dataclass(frozen=True, slots=True)
class _FileFingerprint:
    device: int
    inode: int
    mode: int
    links: int
    size: int
    modified_ns: int
    changed_ns: int


@dataclass(frozen=True, slots=True)
class _StableManifestRead:
    content: bytes
    fingerprint: _FileFingerprint


@dataclass(frozen=True, slots=True)
class _ScannedDirectory:
    entry: SnapshotDirectoryEntry
    fingerprint: _FileFingerprint


@dataclass(frozen=True, slots=True)
class _ScannedFile:
    entry: SnapshotFileEntry
    fingerprint: _FileFingerprint


@dataclass(frozen=True, slots=True)
class _TreeScan:
    directories: tuple[_ScannedDirectory, ...]
    files: tuple[_ScannedFile, ...]

    def directory_entries(self) -> tuple[SnapshotDirectoryEntry, ...]:
        return tuple(item.entry for item in self.directories)

    def file_entries(self) -> tuple[SnapshotFileEntry, ...]:
        return tuple(item.entry for item in self.files)


@dataclass(frozen=True, slots=True)
class _VerifiedNodeSnapshot:
    inspection: NodeSnapshotInspection
    payload_path: Path


@dataclass(slots=True)
class _HeldSourceDatabases:
    entries: tuple[SnapshotDatabaseEntry, ...]


def verify_node_snapshot(snapshot_path: Path) -> NodeSnapshotInspection:
    """Verify one stopped-node snapshot without modifying its contents."""
    return _load_and_verify_node_snapshot(snapshot_path).inspection


def _load_and_verify_node_snapshot(snapshot_path: Path) -> _VerifiedNodeSnapshot:
    snapshot = _require_existing_canonical_directory(
        snapshot_path,
        message="snapshot must be an existing canonical directory.",
    )
    snapshot_status = snapshot.lstat()
    if stat.S_IMODE(snapshot_status.st_mode) != SNAPSHOT_ROOT_MODE:
        raise NodeSnapshotError("snapshot root must have mode 0700.")
    _require_owned_by_current_user(snapshot_status)
    expected_root_entries = tuple(sorted((SNAPSHOT_MANIFEST_NAME, SNAPSHOT_PAYLOAD_NAME)))
    root_entries = _direct_entry_names(snapshot)
    if root_entries != expected_root_entries:
        raise NodeSnapshotError("snapshot root contains an unexpected entry.")

    manifest_path = snapshot / SNAPSHOT_MANIFEST_NAME
    payload_path = snapshot / SNAPSHOT_PAYLOAD_NAME
    manifest = _read_stable_manifest(manifest_path)
    inspection = _parse_manifest(manifest.content, snapshot_path=snapshot)

    payload_status = _require_regular_directory_status(
        payload_path,
        message="snapshot payload must be a regular directory.",
    )
    if stat.S_IMODE(payload_status.st_mode) != SNAPSHOT_ROOT_MODE:
        raise NodeSnapshotError("snapshot payload must have mode 0700.")
    _require_owned_by_current_user(payload_status)
    actual = _scan_tree(payload_path, normalize_private_modes=False)
    if actual.directory_entries() != inspection.directories:
        raise NodeSnapshotError("snapshot directory inventory does not match its manifest.")
    if actual.file_entries() != inspection.files:
        raise NodeSnapshotError("snapshot file inventory does not match its manifest.")

    _validate_recreated_empty_roots(actual)
    _validate_object_inventory(actual.file_entries(), actual.directory_entries())
    _verify_database_inventory(payload_path, inspection.databases, inspection.files)
    final_manifest = _read_stable_manifest(manifest_path)
    if final_manifest != manifest:
        raise NodeSnapshotError("snapshot manifest changed during verification.")
    final = _scan_tree(payload_path, normalize_private_modes=False)
    if final != actual:
        raise NodeSnapshotError("snapshot payload changed during verification.")
    post_scan_manifest = _read_stable_manifest(manifest_path)
    if post_scan_manifest != manifest:
        raise NodeSnapshotError("snapshot manifest changed during verification.")
    final_root_entries = _direct_entry_names(snapshot)
    try:
        final_snapshot_status = snapshot.lstat()
    except OSError as exc:
        raise NodeSnapshotError("snapshot root changed during verification.") from exc
    if final_root_entries != expected_root_entries or _fingerprint(
        final_snapshot_status
    ) != _fingerprint(snapshot_status):
        raise NodeSnapshotError("snapshot root changed during verification.")
    return _VerifiedNodeSnapshot(inspection=inspection, payload_path=payload_path)


def _scan_source_home(app_home: Path) -> _TreeScan:
    home = _require_existing_canonical_directory(
        app_home,
        message="Branespace home must be an existing canonical directory.",
    )
    home_status = home.lstat()
    if stat.S_IMODE(home_status.st_mode) != SNAPSHOT_ROOT_MODE:
        raise NodeSnapshotError(
            "Branespace home root must have mode 0700 before snapshot creation."
        )
    _validate_directory_custody(home_status)
    root_names = _direct_entry_names(home)
    allowed = frozenset(
        (
            *INCLUDED_HOME_ROOTS,
            *EXCLUDED_HOME_ROOTS,
            *_SOURCE_ONLY_OPTIONAL_HOME_ROOTS,
        )
    )
    unexpected = tuple(name for name in root_names if name not in allowed)
    if unexpected:
        raise NodeSnapshotError("Branespace home contains an unclassified root entry.")
    required = frozenset((*REQUIRED_INCLUDED_HOME_ROOTS, *EXCLUDED_HOME_ROOTS))
    if not required.issubset(root_names):
        raise NodeSnapshotError("Branespace home is missing a required root directory.")
    directories: list[_ScannedDirectory] = []
    files: list[_ScannedFile] = []
    for root_name in INCLUDED_HOME_ROOTS:
        root = home / root_name
        if not root.exists() and root_name == "runtime_artifacts":
            continue
        if not root.exists():
            raise NodeSnapshotError("Branespace home is missing an included root directory.")
        scanned = _scan_tree(root, prefix=(root_name,), normalize_private_modes=True)
        directories.extend(scanned.directories)
        files.extend(scanned.files)
    for root_name in EXCLUDED_HOME_ROOTS:
        status = _require_regular_directory_status(
            home / root_name,
            message="excluded home root must be a regular directory.",
        )
        _validate_directory_custody(status)
        directories.append(
            _ScannedDirectory(
                entry=SnapshotDirectoryEntry(path=root_name, mode=0o700),
                fingerprint=_fingerprint(status),
            )
        )
    for root_name in _SOURCE_ONLY_OPTIONAL_HOME_ROOTS:
        if root_name not in root_names:
            continue
        status = _require_regular_directory_status(
            home / root_name,
            message="optional transient home root must be a regular directory.",
        )
        _validate_directory_custody(status)

    final_root_names = _direct_entry_names(home)
    try:
        final_home_status = home.lstat()
    except OSError as exc:
        raise NodeSnapshotError("Branespace home root changed during snapshot inspection.") from exc
    if final_root_names != root_names or _fingerprint(final_home_status) != _fingerprint(
        home_status
    ):
        raise NodeSnapshotError("Branespace home root changed during snapshot inspection.")
    directories.sort(key=lambda item: item.entry.path)
    files.sort(key=lambda item: item.entry.path)
    scan = _TreeScan(directories=tuple(directories), files=tuple(files))
    _validate_source_database_paths(scan.files)
    _validate_object_inventory(scan.file_entries(), scan.directory_entries())
    return scan


def _scan_tree(
    root: Path,
    *,
    prefix: tuple[str, ...] = (),
    normalize_private_modes: bool,
) -> _TreeScan:
    root_status = _require_regular_directory_status(
        root,
        message="snapshot tree root must be a stable regular directory.",
    )
    _validate_directory_custody(root_status)
    root_descriptor = _open_directory(root)
    directories: list[_ScannedDirectory] = []
    files: list[_ScannedFile] = []
    try:
        opened_root = os.fstat(root_descriptor)
        if _fingerprint(opened_root) != _fingerprint(root_status):
            raise NodeSnapshotError("snapshot tree root changed while opening.")
        if prefix:
            directories.append(
                _ScannedDirectory(
                    entry=SnapshotDirectoryEntry(
                        path=_relative_path(prefix),
                        mode=_captured_directory_mode(root_status, normalize_private_modes),
                    ),
                    fingerprint=_fingerprint(root_status),
                )
            )
        _scan_directory_descriptor(
            descriptor=root_descriptor,
            prefix=prefix,
            normalize_private_modes=normalize_private_modes,
            directories=directories,
            files=files,
        )
        after_descriptor = os.fstat(root_descriptor)
        after_path = os.stat(root, follow_symlinks=False)
        if _fingerprint(after_descriptor) != _fingerprint(opened_root) or _fingerprint(
            after_path
        ) != _fingerprint(opened_root):
            raise NodeSnapshotError("snapshot tree root changed during inspection.")
    finally:
        os.close(root_descriptor)

    directories.sort(key=lambda item: item.entry.path)
    files.sort(key=lambda item: item.entry.path)
    return _TreeScan(directories=tuple(directories), files=tuple(files))


def _scan_directory_descriptor(
    *,
    descriptor: int,
    prefix: tuple[str, ...],
    normalize_private_modes: bool,
    directories: list[_ScannedDirectory],
    files: list[_ScannedFile],
) -> None:
    before = os.fstat(descriptor)
    try:
        with os.scandir(descriptor) as iterator:
            names = sorted(entry.name for entry in iterator)
    except OSError as exc:
        raise NodeSnapshotError("snapshot tree could not be enumerated safely.") from exc

    for name in names:
        _validate_path_component(name)
        components = (*prefix, name)
        relative_path = _relative_path(components)
        try:
            entry_status = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        except OSError as exc:
            raise NodeSnapshotError("snapshot tree entry changed during inspection.") from exc
        if stat.S_ISLNK(entry_status.st_mode):
            raise NodeSnapshotError("snapshot tree must not contain symbolic links.")
        if stat.S_ISDIR(entry_status.st_mode):
            _validate_directory_custody(entry_status)
            child_descriptor = _open_directory_at(descriptor, name)
            try:
                child_opened = os.fstat(child_descriptor)
                if _fingerprint(child_opened) != _fingerprint(entry_status):
                    raise NodeSnapshotError("snapshot directory changed while opening.")
                directories.append(
                    _ScannedDirectory(
                        entry=SnapshotDirectoryEntry(
                            path=relative_path,
                            mode=_captured_directory_mode(
                                entry_status,
                                normalize_private_modes,
                            ),
                        ),
                        fingerprint=_fingerprint(entry_status),
                    )
                )
                _check_inventory_bound(directories, files)
                _scan_directory_descriptor(
                    descriptor=child_descriptor,
                    prefix=components,
                    normalize_private_modes=normalize_private_modes,
                    directories=directories,
                    files=files,
                )
                child_after_descriptor = os.fstat(child_descriptor)
                child_after_path = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                if _fingerprint(child_after_descriptor) != _fingerprint(
                    child_opened
                ) or _fingerprint(child_after_path) != _fingerprint(child_opened):
                    raise NodeSnapshotError("snapshot directory changed during inspection.")
            finally:
                os.close(child_descriptor)
            continue
        if not stat.S_ISREG(entry_status.st_mode):
            raise NodeSnapshotError("snapshot tree contains an unsafe file type.")
        _validate_regular_file_custody(entry_status)
        digest, opened_status = _hash_regular_file_at(descriptor, name, entry_status)
        files.append(
            _ScannedFile(
                entry=SnapshotFileEntry(
                    path=relative_path,
                    size_bytes=opened_status.st_size,
                    mode=_captured_file_mode(opened_status, normalize_private_modes),
                    sha256=digest,
                ),
                fingerprint=_fingerprint(opened_status),
            )
        )
        _check_inventory_bound(directories, files)

    after = os.fstat(descriptor)
    if _fingerprint(after) != _fingerprint(before):
        raise NodeSnapshotError("snapshot directory changed during inspection.")


def _validate_source_database_paths(files: Sequence[_ScannedFile]) -> None:
    paths = frozenset(item.entry.path for item in files)
    if _CORE_DATABASE_PATH not in paths:
        raise NodeSnapshotError("Branespace home has no Core database.")
    for path in paths:
        if path.startswith("data/") and path.endswith(_SQLITE_SIDECAR_SUFFIXES):
            raise NodeSnapshotError("an active SQLite sidecar prevents a stopped-node snapshot.")
        if (
            path.startswith("data/")
            and path.endswith(".sqlite3")
            and path != _CORE_DATABASE_PATH
            and _PLUGIN_DATABASE_PATTERN.fullmatch(path) is None
        ):
            raise NodeSnapshotError("data contains an unclassified SQLite database.")


def _durable_database_paths(scan: _TreeScan) -> tuple[str, ...]:
    return tuple(
        sorted(
            item.entry.path
            for item in scan.files
            if item.entry.path == _CORE_DATABASE_PATH
            or _PLUGIN_DATABASE_PATTERN.fullmatch(item.entry.path) is not None
        )
    )


def _coordination_database_paths(app_home: Path) -> tuple[Path, ...]:
    coordination_root = app_home / "runs" / "coordination"
    if not coordination_root.exists():
        return ()
    scan = _scan_tree(coordination_root, normalize_private_modes=True)
    paths_by_relative = {item.entry.path: item for item in scan.files}
    for relative_path in paths_by_relative:
        if relative_path.endswith(_SQLITE_SIDECAR_SUFFIXES):
            raise NodeSnapshotError("an active coordination SQLite sidecar was detected.")
    return tuple(
        coordination_root.joinpath(*PurePosixPath(item.entry.path).parts)
        for item in scan.files
        if item.entry.path.endswith(".sqlite3")
    )


@contextmanager
def _hold_source_database_locks(
    app_home: Path,
    scan: _TreeScan,
) -> Iterator[_HeldSourceDatabases]:
    durable_relative_paths = _durable_database_paths(scan)
    coordination_paths = _coordination_database_paths(app_home)
    try:
        with hold_stopped_node_databases(
            app_home=app_home,
            core_revision=snapshot_storage_revision(app_home),
            durable_relative_paths=durable_relative_paths,
            coordination_database_paths=coordination_paths,
        ) as held:
            yield _HeldSourceDatabases(
                entries=tuple(_database_entry_from_evidence(item) for item in held.evidence),
            )
    except NodeSnapshotDatabaseError as exc:
        raise NodeSnapshotError(
            "node database custody could not prove that every process is stopped."
        ) from exc


def _verify_database_inventory(
    payload_root: Path,
    expected_databases: Sequence[SnapshotDatabaseEntry],
    files: Sequence[SnapshotFileEntry],
) -> None:
    file_paths = frozenset(entry.path for entry in files)
    for path in file_paths:
        if path.startswith("data/") and path.endswith(_SQLITE_SIDECAR_SUFFIXES):
            raise NodeSnapshotError("snapshot contains a SQLite sidecar file.")
        if (
            path.startswith("data/")
            and path.endswith(".sqlite3")
            and path != _CORE_DATABASE_PATH
            and _PLUGIN_DATABASE_PATTERN.fullmatch(path) is None
        ):
            raise NodeSnapshotError("snapshot contains an unclassified SQLite database.")
    discovered = tuple(
        sorted(
            path
            for path in file_paths
            if path == _CORE_DATABASE_PATH or _PLUGIN_DATABASE_PATTERN.fullmatch(path) is not None
        )
    )
    if discovered != tuple(entry.path for entry in expected_databases):
        raise NodeSnapshotError("snapshot database inventory is incomplete or unexpected.")
    try:
        actual = tuple(
            _database_entry_from_evidence(item)
            for item in inspect_snapshot_databases(
                payload_root=payload_root,
                core_revision=snapshot_storage_revision(payload_root),
                durable_relative_paths=discovered,
            )
        )
    except NodeSnapshotDatabaseError as exc:
        raise NodeSnapshotError("snapshot contains an invalid SQLite database.") from exc
    if actual != tuple(expected_databases):
        raise NodeSnapshotError("snapshot database ledger does not match its manifest.")


def _database_entry_from_evidence(
    evidence: DatabaseSnapshotEvidence,
) -> SnapshotDatabaseEntry:
    ledger: list[dict[str, object]] = []
    for row in evidence.migration_ledger:
        if isinstance(row, CoreMigrationSnapshotEvidence):
            ledger.append(
                {
                    "applied_at": row.applied_at,
                    "checksum": row.checksum,
                    "name": row.name,
                    "version": row.version,
                }
            )
        elif isinstance(row, PluginMigrationSnapshotEvidence):
            ledger.append(
                {
                    "applied_at": row.applied_at,
                    "checksum": row.checksum,
                    "manifest_digest": row.manifest_digest,
                    "migration_path": row.migration_path,
                    "name": row.name,
                    "plugin_id": row.plugin_id,
                    "plugin_version": row.plugin_version,
                    "sequence": row.sequence,
                }
            )
        else:
            raise NodeSnapshotError("database migration evidence is invalid.")
    return SnapshotDatabaseEntry(
        path=evidence.relative_path,
        kind=evidence.kind,
        plugin_id=evidence.plugin_id,
        migration_ledger=tuple(ledger),
    )


def _validate_recreated_empty_roots(scan: _TreeScan) -> None:
    directory_paths = frozenset(item.entry.path for item in scan.directories)
    file_paths = frozenset(item.entry.path for item in scan.files)
    for root in RECREATED_EMPTY_HOME_ROOTS:
        if root not in directory_paths:
            raise NodeSnapshotError("snapshot omitted an empty recreated root.")
        if any(path.startswith(root + "/") for path in (*directory_paths, *file_paths)):
            raise NodeSnapshotError("snapshot contains excluded root content.")


def _validate_object_inventory(
    files: Sequence[SnapshotFileEntry],
    directories: Sequence[SnapshotDirectoryEntry] = (),
) -> None:
    for entry in directories:
        if not entry.path.startswith("objects/"):
            continue
        parts = PurePosixPath(entry.path).parts
        if (
            parts == ("objects", "sha256")
            or len(parts) == 3
            and parts[:2] == ("objects", "sha256")
            and re.fullmatch(r"[0-9a-f]{2}", parts[2]) is not None
        ):
            continue
        raise NodeSnapshotError("object store contains an unclassified directory.")
    for entry in files:
        if not entry.path.startswith("objects/"):
            continue
        parts = PurePosixPath(entry.path).parts
        if len(parts) != 4 or parts[:2] != ("objects", "sha256"):
            raise NodeSnapshotError("object store contains an unclassified file.")
        digest_prefix, digest = parts[2], parts[3]
        if (
            len(digest_prefix) != 2
            or _SHA256_PATTERN.fullmatch(digest) is None
            or digest_prefix != digest[:2]
            or entry.sha256 != digest
        ):
            raise NodeSnapshotError("content-addressed object filename or hash is invalid.")


def _read_stable_manifest(path: Path) -> _StableManifestRead:
    status = path.lstat()
    _validate_regular_file_custody(status)
    if stat.S_IMODE(status.st_mode) != SNAPSHOT_MANIFEST_MODE:
        raise NodeSnapshotError("snapshot manifest must have mode 0400.")
    if status.st_size > MAX_MANIFEST_BYTES:
        raise NodeSnapshotError("snapshot manifest exceeds its size limit.")
    parent_descriptor = _open_directory(path.parent)
    try:
        content, opened = _read_regular_file_at(
            parent_descriptor,
            path.name,
            status,
            maximum_bytes=MAX_MANIFEST_BYTES,
        )
    finally:
        os.close(parent_descriptor)
    if opened.st_size != len(content):
        raise NodeSnapshotError("snapshot manifest size changed during reading.")
    return _StableManifestRead(
        content=content,
        fingerprint=_fingerprint(opened),
    )


def _hash_regular_file_at(
    parent_descriptor: int,
    name: str,
    expected: os.stat_result,
) -> tuple[str, os.stat_result]:
    descriptor = _open_regular_file_at(parent_descriptor, name)
    try:
        opened = os.fstat(descriptor)
        if _fingerprint(opened) != _fingerprint(expected):
            raise NodeSnapshotError("snapshot file changed while opening.")
        digest = hashlib.sha256()
        bytes_read = 0
        while True:
            chunk = os.read(descriptor, _READ_CHUNK_BYTES)
            if not chunk:
                break
            bytes_read += len(chunk)
            digest.update(chunk)
        after_descriptor = os.fstat(descriptor)
        after_path = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        if (
            bytes_read != opened.st_size
            or _fingerprint(after_descriptor) != _fingerprint(opened)
            or _fingerprint(after_path) != _fingerprint(opened)
        ):
            raise NodeSnapshotError("snapshot file changed during reading.")
        return digest.hexdigest(), opened
    finally:
        os.close(descriptor)


def _read_regular_file_at(
    parent_descriptor: int,
    name: str,
    expected: os.stat_result,
    *,
    maximum_bytes: int,
) -> tuple[bytes, os.stat_result]:
    descriptor = _open_regular_file_at(parent_descriptor, name)
    try:
        opened = os.fstat(descriptor)
        if _fingerprint(opened) != _fingerprint(expected):
            raise NodeSnapshotError("snapshot file changed while opening.")
        content = bytearray()
        while len(content) <= maximum_bytes:
            chunk = os.read(descriptor, min(_READ_CHUNK_BYTES, maximum_bytes + 1 - len(content)))
            if not chunk:
                break
            content.extend(chunk)
        if len(content) > maximum_bytes:
            raise NodeSnapshotError("snapshot file exceeds its read limit.")
        after_descriptor = os.fstat(descriptor)
        after_path = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        if (
            len(content) != opened.st_size
            or _fingerprint(after_descriptor) != _fingerprint(opened)
            or _fingerprint(after_path) != _fingerprint(opened)
        ):
            raise NodeSnapshotError("snapshot file changed during reading.")
        return bytes(content), opened
    finally:
        os.close(descriptor)


def _direct_entry_names(path: Path) -> tuple[str, ...]:
    descriptor = _open_directory(path)
    try:
        before = os.fstat(descriptor)
        with os.scandir(descriptor) as iterator:
            names = tuple(sorted(entry.name for entry in iterator))
        for name in names:
            _validate_path_component(name)
            status = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if stat.S_ISLNK(status.st_mode):
                raise NodeSnapshotError("snapshot root must not contain symbolic links.")
        if _fingerprint(os.fstat(descriptor)) != _fingerprint(before):
            raise NodeSnapshotError("snapshot root changed during enumeration.")
        return names
    except NodeSnapshotError:
        raise
    except OSError as exc:
        raise NodeSnapshotError("snapshot root could not be enumerated safely.") from exc
    finally:
        os.close(descriptor)


def _open_directory(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    flags |= _required_open_flag("O_DIRECTORY")
    flags |= _required_open_flag("O_NOFOLLOW")
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise NodeSnapshotError("snapshot directory could not be opened safely.") from exc
    try:
        status = os.fstat(descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    if not stat.S_ISDIR(status.st_mode):
        os.close(descriptor)
        raise NodeSnapshotError("snapshot directory has an unsafe file type.")
    return descriptor


def _open_directory_at(parent_descriptor: int, name: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    flags |= _required_open_flag("O_DIRECTORY")
    flags |= _required_open_flag("O_NOFOLLOW")
    try:
        descriptor = os.open(name, flags, dir_fd=parent_descriptor)
    except OSError as exc:
        raise NodeSnapshotError("snapshot directory could not be opened safely.") from exc
    try:
        status = os.fstat(descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    if not stat.S_ISDIR(status.st_mode):
        os.close(descriptor)
        raise NodeSnapshotError("snapshot directory has an unsafe file type.")
    return descriptor


def _open_regular_file_at(parent_descriptor: int, name: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= _required_open_flag("O_NOFOLLOW")
    try:
        descriptor = os.open(name, flags, dir_fd=parent_descriptor)
    except OSError as exc:
        raise NodeSnapshotError("snapshot file could not be opened safely.") from exc
    try:
        status = os.fstat(descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1:
        os.close(descriptor)
        raise NodeSnapshotError("snapshot file has unsafe custody.")
    return descriptor


def _require_existing_canonical_directory(path: Path, *, message: str) -> Path:
    selected = Path(path).expanduser()
    if not selected.is_absolute():
        selected = selected.absolute()
    try:
        status = selected.lstat()
        if stat.S_ISLNK(status.st_mode):
            raise NodeSnapshotError(message)
        selected = selected.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise NodeSnapshotError(message) from exc
    if not stat.S_ISDIR(status.st_mode) or stat.S_ISLNK(status.st_mode):
        raise NodeSnapshotError(message)
    return selected


def _require_regular_directory_status(path: Path, *, message: str) -> os.stat_result:
    try:
        status = path.lstat()
    except OSError as exc:
        raise NodeSnapshotError(message) from exc
    if not stat.S_ISDIR(status.st_mode) or stat.S_ISLNK(status.st_mode):
        raise NodeSnapshotError(message)
    return status


def _validate_directory_custody(status: os.stat_result) -> None:
    if not stat.S_ISDIR(status.st_mode):
        raise NodeSnapshotError("snapshot directory has an unsafe file type.")
    _require_owned_by_current_user(status)
    mode = stat.S_IMODE(status.st_mode)
    if mode & 0o022 or mode & 0o500 != 0o500:
        raise NodeSnapshotError("snapshot directory custody is not private and traversable.")


def _validate_regular_file_custody(status: os.stat_result) -> None:
    if not stat.S_ISREG(status.st_mode):
        raise NodeSnapshotError("snapshot entry is not a regular file.")
    if status.st_nlink != 1:
        raise NodeSnapshotError("snapshot tree must not contain hard-linked files.")
    _require_owned_by_current_user(status)
    mode = stat.S_IMODE(status.st_mode)
    if mode & 0o022 or mode & 0o400 != 0o400:
        raise NodeSnapshotError("snapshot file custody is not private and readable.")


def _require_owned_by_current_user(status: os.stat_result) -> None:
    effective_user_id = getattr(os, "geteuid", None)
    if callable(effective_user_id) and status.st_uid != effective_user_id():
        raise NodeSnapshotError("snapshot tree contains content owned by another user.")


def _captured_directory_mode(status: os.stat_result, normalize: bool) -> int:
    mode = stat.S_IMODE(status.st_mode)
    return (mode & 0o700) if normalize else mode


def _captured_file_mode(status: os.stat_result, normalize: bool) -> int:
    mode = stat.S_IMODE(status.st_mode)
    return (mode & 0o700) if normalize else mode


def _fingerprint(status: os.stat_result) -> _FileFingerprint:
    return _FileFingerprint(
        device=status.st_dev,
        inode=status.st_ino,
        mode=status.st_mode,
        links=status.st_nlink,
        size=status.st_size,
        modified_ns=status.st_mtime_ns,
        changed_ns=status.st_ctime_ns,
    )


def _relative_path(components: Sequence[str]) -> str:
    if not components or len(components) > _MAX_RELATIVE_PATH_DEPTH:
        raise NodeSnapshotError("snapshot path depth is invalid.")
    for component in components:
        _validate_path_component(component)
    value = "/".join(components)
    if len(value.encode("utf-8", errors="strict")) > _MAX_RELATIVE_PATH_BYTES:
        raise NodeSnapshotError("snapshot relative path is too long.")
    return value


def _validate_path_component(value: str) -> None:
    if (
        type(value) is not str
        or not value
        or value in {".", ".."}
        or "/" in value
        or "\x00" in value
    ):
        raise NodeSnapshotError("snapshot path component is invalid.")
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise NodeSnapshotError("snapshot path component is not valid UTF-8.") from exc


def _check_inventory_bound(
    directories: Sequence[_ScannedDirectory],
    files: Sequence[_ScannedFile],
) -> None:
    if len(directories) + len(files) > MAX_INVENTORY_ENTRIES:
        raise NodeSnapshotError("snapshot inventory exceeds its entry limit.")


def _required_open_flag(name: str) -> int:
    value = getattr(os, name, None)
    if type(value) is not int or value == 0:
        raise NodeSnapshotError(f"required snapshot filesystem flag is unavailable: {name}.")
    return value
