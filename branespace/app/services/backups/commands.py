from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from branespace import __version__
from branespace.app.runtime.plugins.artifact_filesystem import rename_directory_no_replace
from branespace.app.services.backups.admission import snapshot_storage_revision
from branespace.app.services.backups.dtos import (
    NodeSnapshotCreationResult,
    NodeSnapshotError,
    NodeSnapshotRestoreResult,
    SnapshotFileEntry,
)
from branespace.app.services.backups.queries import (
    _fingerprint,
    _hold_source_database_locks,
    _load_and_verify_node_snapshot,
    _open_directory,
    _required_open_flag,
    _scan_source_home,
    _scan_tree,
    _TreeScan,
    _validate_object_inventory,
    _verify_database_inventory,
)
from branespace.app.services.backups.results import (
    SNAPSHOT_MANIFEST_MODE,
    SNAPSHOT_MANIFEST_NAME,
    SNAPSHOT_PAYLOAD_NAME,
    SNAPSHOT_ROOT_MODE,
    build_manifest_bytes,
)
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

_COPY_CHUNK_BYTES = 1_048_576
_MAX_COMPATIBILITY_LOCK_BYTES = 1_048_576
_COMPATIBILITY_LOCK_SCHEMA_ID = "branespace.release_compatibility_lock.v1"
_COMPATIBILITY_LOCK_FIELDS = frozenset(
    {
        "artifacts",
        "catalogs",
        "dependency_locks",
        "memory_candidate_probe",
        "models",
        "ollama",
        "operator_documents",
        "plugins",
        "provider_sidecars",
        "qualified_host",
        "release",
        "schema_id",
        "schema_version",
        "source_pins",
    }
)
_COMPATIBILITY_RELEASE = {
    "channel": "internal_private_engineering_rc",
    "execution_profile": "agent.run.sequential.trusted_host.v1",
    "product": "branespace",
    "support_envelope": "macos_arm64_single_node_loopback.v1",
    "version": __version__,
}
_COMPATIBILITY_SOURCE_REPOSITORIES = {
    "agentic_engine": "agentic_engine",
    "core": "branespace",
    "macos_computer_resource": "agentic_computer_resource_local",
    "memory": "memory",
    "ollama_provider": "provider.ollama",
    "openai_provider": "provider.openai",
    "public_text_link_filter": "provider.public_text_link_filter",
    "spatial_local_lexical": "spatial.local_lexical",
}
_GIT_COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}")


def create_node_snapshot(
    *,
    app_home: Path,
    destination: Path,
    node_is_stopped: bool,
    compatibility_lock_path: Path | None = None,
) -> NodeSnapshotCreationResult:
    """Create one private whole-home snapshot after stopped-node validation."""

    if node_is_stopped is not True:
        raise NodeSnapshotError(
            "snapshot creation requires explicit confirmation that every node process is stopped."
        )
    home = _canonical_existing_home(app_home)
    target, parent = _canonical_absent_target(destination, label="snapshot destination")
    if target == home or target.is_relative_to(home):
        raise NodeSnapshotError("snapshot destination must be outside the Branespace home.")
    compatibility_digest = (
        None
        if compatibility_lock_path is None
        else _sha256_stable_external_file(compatibility_lock_path)
    )

    try:
        with personal_storage_maintenance(home, require_existing=True):
            snapshot_storage_revision(home)
            return _create_stopped_snapshot(home, target, parent, compatibility_digest)
    except CoreStorageUnavailable as exc:
        raise NodeSnapshotError(str(exc)) from exc


def _create_stopped_snapshot(
    home: Path, target: Path, parent: Path, compatibility_digest: str | None
) -> NodeSnapshotCreationResult:
    initial_scan = _scan_source_home(home)
    _validate_runtime_artifact_source_inventory(initial_scan)
    with _hold_source_database_locks(home, initial_scan) as held_databases:
        locked_scan = _scan_source_home(home)
        if locked_scan != initial_scan:
            raise NodeSnapshotError("Branespace home changed while database locks were acquired.")

        stage = _create_private_stage(parent, target.name, purpose="snapshot")
        stage_exists = True
        try:
            payload = stage / SNAPSHOT_PAYLOAD_NAME
            _materialize_tree(
                source_root=home,
                destination_root=payload,
                scan=locked_scan,
            )
            copied_scan = _scan_tree(payload, normalize_private_modes=False)
            if copied_scan.directory_entries() != locked_scan.directory_entries():
                raise NodeSnapshotError("private snapshot stage has a directory mismatch.")
            if copied_scan.file_entries() != locked_scan.file_entries():
                raise NodeSnapshotError("private snapshot stage has a file mismatch.")

            final_source_scan = _scan_source_home(home)
            if final_source_scan != locked_scan:
                raise NodeSnapshotError("Branespace home changed during snapshot creation.")

            manifest_bytes = build_manifest_bytes(
                created_at_utc=_utc_timestamp(),
                core_version=__version__,
                compatibility_lock_sha256=compatibility_digest,
                directories=copied_scan.directory_entries(),
                files=copied_scan.file_entries(),
                databases=held_databases.entries,
            )
            _write_manifest(stage, manifest_bytes)
            _fsync_directory(stage)

            verified = _load_and_verify_node_snapshot(stage).inspection
            if not _publish_directory_no_replace(stage, target):
                raise NodeSnapshotError("snapshot destination appeared before publication.")
            stage_exists = False
            _fsync_published_parent(parent, subject="snapshot")
            return NodeSnapshotCreationResult(
                snapshot_path=target,
                file_count=len(verified.files),
                database_count=len(verified.databases),
                total_bytes=verified.total_bytes,
            )
        finally:
            if stage_exists:
                _discard_private_stage(stage)


def restore_node_snapshot(
    *,
    snapshot_path: Path,
    app_home: Path,
) -> NodeSnapshotRestoreResult:
    """Restore one verified snapshot atomically into an absent local home."""

    verified = _load_and_verify_node_snapshot(snapshot_path)
    target, parent = _canonical_absent_target(app_home, label="restore target")
    snapshot = verified.inspection.snapshot_path
    if target == snapshot or target.is_relative_to(snapshot):
        raise NodeSnapshotError("restore target must be outside the snapshot directory.")

    source_scan = _scan_tree(verified.payload_path, normalize_private_modes=False)
    if source_scan.directory_entries() != verified.inspection.directories:
        raise NodeSnapshotError("snapshot changed before restore materialization.")
    if source_scan.file_entries() != verified.inspection.files:
        raise NodeSnapshotError("snapshot changed before restore materialization.")

    stage = _create_private_stage(parent, target.name, purpose="restore")
    stage_exists = True
    try:
        _materialize_tree(
            source_root=verified.payload_path,
            destination_root=stage,
            scan=source_scan,
            destination_already_exists=True,
        )
        restored_scan = _scan_tree(stage, normalize_private_modes=False)
        if restored_scan.directory_entries() != verified.inspection.directories:
            raise NodeSnapshotError("restored home directory inventory is invalid.")
        if restored_scan.file_entries() != verified.inspection.files:
            raise NodeSnapshotError("restored home file inventory is invalid.")
        _validate_object_inventory(
            restored_scan.file_entries(),
            restored_scan.directory_entries(),
        )
        _verify_database_inventory(
            stage,
            verified.inspection.databases,
            restored_scan.file_entries(),
        )

        final_snapshot = _load_and_verify_node_snapshot(snapshot_path).inspection
        if final_snapshot != verified.inspection:
            raise NodeSnapshotError("snapshot changed during restore.")
        if not _publish_directory_no_replace(stage, target):
            raise NodeSnapshotError("restore target appeared before publication.")
        stage_exists = False
        _fsync_published_parent(parent, subject="restored home")
        return NodeSnapshotRestoreResult(
            home_path=target,
            file_count=len(verified.inspection.files),
            database_count=len(verified.inspection.databases),
            total_bytes=verified.inspection.total_bytes,
        )
    finally:
        if stage_exists:
            _discard_private_stage(stage)


def _materialize_tree(
    *,
    source_root: Path,
    destination_root: Path,
    scan: _TreeScan,
    destination_already_exists: bool = False,
) -> None:
    if destination_already_exists:
        status = destination_root.lstat()
        if not stat.S_ISDIR(status.st_mode) or stat.S_IMODE(status.st_mode) != SNAPSHOT_ROOT_MODE:
            raise NodeSnapshotError("private restore stage has invalid custody.")
        if any(destination_root.iterdir()):
            raise NodeSnapshotError("private restore stage is not empty.")
    else:
        try:
            destination_root.mkdir(mode=SNAPSHOT_ROOT_MODE)
        except OSError as exc:
            raise NodeSnapshotError("private snapshot payload could not be created.") from exc
        destination_root.chmod(SNAPSHOT_ROOT_MODE)

    directory_entries = tuple(item.entry for item in scan.directories)
    for entry in sorted(directory_entries, key=lambda item: (_path_depth(item.path), item.path)):
        destination = _joined_path(destination_root, entry.path)
        try:
            destination.mkdir(mode=SNAPSHOT_ROOT_MODE)
            destination.chmod(SNAPSHOT_ROOT_MODE)
        except OSError as exc:
            raise NodeSnapshotError("snapshot directory could not be materialized.") from exc

    for scanned_file in scan.files:
        _copy_scanned_file(
            source_root=source_root,
            destination_root=destination_root,
            scanned_file=scanned_file,
        )

    for entry in sorted(
        directory_entries,
        key=lambda item: (_path_depth(item.path), item.path),
        reverse=True,
    ):
        destination = _joined_path(destination_root, entry.path)
        try:
            destination.chmod(entry.mode)
            _fsync_directory(destination)
        except OSError as exc:
            raise NodeSnapshotError("snapshot directory mode could not be sealed.") from exc
    destination_root.chmod(SNAPSHOT_ROOT_MODE)
    _fsync_directory(destination_root)


def _copy_scanned_file(
    *,
    source_root: Path,
    destination_root: Path,
    scanned_file: object,
) -> None:
    entry = getattr(scanned_file, "entry", None)
    expected_fingerprint = getattr(scanned_file, "fingerprint", None)
    if not isinstance(entry, SnapshotFileEntry) or expected_fingerprint is None:
        raise NodeSnapshotError("snapshot file capture is invalid.")
    source = _joined_path(source_root, entry.path)
    destination = _joined_path(destination_root, entry.path)
    source_parent_descriptor = _open_directory(source.parent)
    source_descriptor: int | None = None
    destination_descriptor: int | None = None
    try:
        source_flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
        source_flags |= getattr(os, "O_NONBLOCK", 0)
        source_flags |= _required_open_flag("O_NOFOLLOW")
        source_descriptor = os.open(source.name, source_flags, dir_fd=source_parent_descriptor)
        opened_source = os.fstat(source_descriptor)
        if (
            not stat.S_ISREG(opened_source.st_mode)
            or opened_source.st_nlink != 1
            or _fingerprint(opened_source) != expected_fingerprint
        ):
            raise NodeSnapshotError("snapshot source file changed while opening.")

        destination_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        destination_flags |= getattr(os, "O_CLOEXEC", 0)
        destination_flags |= _required_open_flag("O_NOFOLLOW")
        destination_descriptor = os.open(destination, destination_flags, 0o600)
        digest = hashlib.sha256()
        bytes_copied = 0
        while True:
            chunk = os.read(source_descriptor, _COPY_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
            bytes_copied += len(chunk)
            _write_all(destination_descriptor, chunk)
        os.fchmod(destination_descriptor, entry.mode)
        os.fsync(destination_descriptor)

        after_source_descriptor = os.fstat(source_descriptor)
        after_source_path = os.stat(
            source.name,
            dir_fd=source_parent_descriptor,
            follow_symlinks=False,
        )
        destination_status = os.fstat(destination_descriptor)
        if (
            bytes_copied != entry.size_bytes
            or digest.hexdigest() != entry.sha256
            or _fingerprint(after_source_descriptor) != expected_fingerprint
            or _fingerprint(after_source_path) != expected_fingerprint
            or not stat.S_ISREG(destination_status.st_mode)
            or destination_status.st_size != entry.size_bytes
            or stat.S_IMODE(destination_status.st_mode) != entry.mode
        ):
            raise NodeSnapshotError("snapshot file changed or copied incorrectly.")
    except NodeSnapshotError:
        raise
    except OSError as exc:
        raise NodeSnapshotError("snapshot file could not be copied safely.") from exc
    finally:
        if destination_descriptor is not None:
            os.close(destination_descriptor)
        if source_descriptor is not None:
            os.close(source_descriptor)
        os.close(source_parent_descriptor)


def _write_manifest(stage: Path, content: bytes) -> None:
    descriptor: int | None = None
    path = stage / SNAPSHOT_MANIFEST_NAME
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
    flags |= _required_open_flag("O_NOFOLLOW")
    try:
        descriptor = os.open(path, flags, 0o600)
        _write_all(descriptor, content)
        os.fchmod(descriptor, SNAPSHOT_MANIFEST_MODE)
        os.fsync(descriptor)
        status = os.fstat(descriptor)
        if (
            not stat.S_ISREG(status.st_mode)
            or status.st_nlink != 1
            or status.st_size != len(content)
            or stat.S_IMODE(status.st_mode) != SNAPSHOT_MANIFEST_MODE
        ):
            raise NodeSnapshotError("snapshot manifest was not sealed correctly.")
    except NodeSnapshotError:
        raise
    except OSError as exc:
        raise NodeSnapshotError("snapshot manifest could not be written safely.") from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _create_private_stage(parent: Path, target_name: str, *, purpose: str) -> Path:
    for _ in range(128):
        candidate = parent / f".{target_name}.{purpose}-{secrets.token_hex(16)}"
        try:
            candidate.mkdir(mode=SNAPSHOT_ROOT_MODE)
            candidate.chmod(SNAPSHOT_ROOT_MODE)
            status = candidate.lstat()
            if (
                not stat.S_ISDIR(status.st_mode)
                or stat.S_IMODE(status.st_mode) != SNAPSHOT_ROOT_MODE
            ):
                raise NodeSnapshotError("private snapshot stage has invalid custody.")
            return candidate
        except FileExistsError:
            continue
        except NodeSnapshotError:
            _discard_private_stage(candidate)
            raise
        except OSError as exc:
            raise NodeSnapshotError("private snapshot stage could not be allocated.") from exc
    raise NodeSnapshotError("private snapshot stage could not be allocated.")


def _validate_runtime_artifact_source_inventory(scan: _TreeScan) -> None:
    for item in scan.files:
        parts = PurePosixPath(item.entry.path).parts
        if len(parts) == 2 and parts[0] == "runtime_artifacts":
            raise NodeSnapshotError(
                f"runtime_artifacts contains an unexpected top-level file: {parts[1]}."
            )
    for item in scan.directories:
        parts = PurePosixPath(item.entry.path).parts
        if parts == ("runtime_artifacts",):
            if stat.S_IMODE(item.fingerprint.mode) != SNAPSHOT_ROOT_MODE:
                raise NodeSnapshotError(
                    "runtime_artifacts root must have mode 0700 before snapshot creation."
                )
            continue
        if len(parts) != 2 or parts[0] != "runtime_artifacts":
            continue
        child = parts[1]
        if child.startswith((".tmp", ".publish")):
            raise NodeSnapshotError(
                f"runtime_artifacts contains unfinished staging scratch: {child}."
            )
        raw_mode = stat.S_IMODE(item.fingerprint.mode)
        if raw_mode != 0o500:
            if len(child) == 64 and all(character in "0123456789abcdef" for character in child):
                raise NodeSnapshotError(
                    f"runtime artifact stage sha256:{child} is not sealed (mode {raw_mode:04o})."
                )
            raise NodeSnapshotError(
                f"runtime_artifacts directory {child} must have sealed mode 0500."
            )


def _publish_directory_no_replace(source: Path, destination: Path) -> bool:
    if source.parent != destination.parent:
        raise NodeSnapshotError("atomic snapshot publication requires one parent directory.")
    parent_descriptor = _open_directory(source.parent)
    try:
        return rename_directory_no_replace(
            parent_descriptor=parent_descriptor,
            source_name=source.name,
            destination_name=destination.name,
            error_type=NodeSnapshotError,
            unavailable_message="atomic no-replace snapshot publication is unavailable.",
            failed_message="atomic snapshot publication failed closed.",
        )
    finally:
        os.close(parent_descriptor)


def _canonical_existing_home(path: Path) -> Path:
    selected = Path(path).expanduser()
    if not selected.is_absolute():
        selected = selected.absolute()
    try:
        status = selected.lstat()
        if stat.S_ISLNK(status.st_mode) or not stat.S_ISDIR(status.st_mode):
            raise NodeSnapshotError("Branespace home must be an existing canonical directory.")
        return selected.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise NodeSnapshotError("Branespace home must be an existing canonical directory.") from exc


def _canonical_absent_target(path: Path, *, label: str) -> tuple[Path, Path]:
    selected = Path(path).expanduser()
    if not selected.is_absolute():
        selected = selected.absolute()
    if selected.name in {"", ".", ".."}:
        raise NodeSnapshotError(f"{label} is invalid.")
    original_parent = selected.parent
    try:
        parent_status = original_parent.lstat()
        if not stat.S_ISDIR(parent_status.st_mode):
            raise NodeSnapshotError(f"{label} parent must be a canonical directory.")
        parent = original_parent.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise NodeSnapshotError(f"{label} parent must be a canonical directory.") from exc
    target = parent / selected.name
    if os.path.lexists(selected) or os.path.lexists(target):
        raise NodeSnapshotError(f"{label} must be absent.")
    return target, parent


def _sha256_stable_external_file(path: Path) -> str:
    selected = Path(path).expanduser()
    if not selected.is_absolute():
        selected = selected.absolute()
    try:
        before = selected.lstat()
        if stat.S_ISLNK(before.st_mode):
            raise NodeSnapshotError("compatibility lock must be a canonical regular file.")
        selected = selected.resolve(strict=True)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_mode & 0o022:
            raise NodeSnapshotError("compatibility lock has unsafe file custody.")
        parent_descriptor = _open_directory(selected.parent)
        try:
            flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
            flags |= _required_open_flag("O_NOFOLLOW")
            descriptor = os.open(selected.name, flags, dir_fd=parent_descriptor)
            try:
                opened = os.fstat(descriptor)
                if _fingerprint(opened) != _fingerprint(before):
                    raise NodeSnapshotError("compatibility lock changed while opening.")
                digest = hashlib.sha256()
                content = bytearray()
                while chunk := os.read(descriptor, _COPY_CHUNK_BYTES):
                    digest.update(chunk)
                    content.extend(chunk)
                    if len(content) > _MAX_COMPATIBILITY_LOCK_BYTES:
                        raise NodeSnapshotError("compatibility lock exceeds its size limit.")
                after_descriptor = os.fstat(descriptor)
                after_path = os.stat(
                    selected.name,
                    dir_fd=parent_descriptor,
                    follow_symlinks=False,
                )
                if _fingerprint(after_descriptor) != _fingerprint(opened) or _fingerprint(
                    after_path
                ) != _fingerprint(opened):
                    raise NodeSnapshotError("compatibility lock changed while hashing.")
                _validate_release_compatibility_lock_bytes(bytes(content))
                validated_descriptor = os.fstat(descriptor)
                validated_path = os.stat(
                    selected.name,
                    dir_fd=parent_descriptor,
                    follow_symlinks=False,
                )
                if _fingerprint(validated_descriptor) != _fingerprint(opened) or _fingerprint(
                    validated_path
                ) != _fingerprint(opened):
                    raise NodeSnapshotError("compatibility lock changed during validation.")
                return digest.hexdigest()
            finally:
                os.close(descriptor)
        finally:
            os.close(parent_descriptor)
    except NodeSnapshotError:
        raise
    except OSError as exc:
        raise NodeSnapshotError("compatibility lock could not be read safely.") from exc


def _validate_release_compatibility_lock_bytes(content: bytes) -> None:
    try:
        value = json.loads(
            content,
            object_pairs_hook=_reject_duplicate_json_keys,
            parse_constant=_reject_nonfinite_json_number,
        )
        _require_canonical_json_value(value, depth=0)
        canonical = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, UnicodeError, ValueError) as exc:
        raise NodeSnapshotError("compatibility lock is not strict canonical JSON.") from exc
    if canonical != content or type(value) is not dict:
        raise NodeSnapshotError("compatibility lock is not strict canonical JSON.")
    if frozenset(value) != _COMPATIBILITY_LOCK_FIELDS:
        raise NodeSnapshotError("compatibility lock has an invalid closed field set.")
    if (
        value.get("schema_id") != _COMPATIBILITY_LOCK_SCHEMA_ID
        or type(value.get("schema_version")) is not int
        or value.get("schema_version") != 1
    ):
        raise NodeSnapshotError("compatibility lock schema identity is unsupported.")
    release = value.get("release")
    if type(release) is not dict or release != _COMPATIBILITY_RELEASE:
        raise NodeSnapshotError("compatibility lock release identity does not match Core.")
    source_pins = value.get("source_pins")
    if type(source_pins) is not dict or frozenset(source_pins) != frozenset(
        _COMPATIBILITY_SOURCE_REPOSITORIES
    ):
        raise NodeSnapshotError("compatibility lock source-pin set is invalid.")
    for role, repository_id in _COMPATIBILITY_SOURCE_REPOSITORIES.items():
        pin = source_pins.get(role)
        if (
            type(pin) is not dict
            or frozenset(pin) != {"commit", "repository_id"}
            or pin.get("repository_id") != repository_id
            or type(pin.get("commit")) is not str
            or _GIT_COMMIT_PATTERN.fullmatch(pin["commit"]) is None
        ):
            raise NodeSnapshotError("compatibility lock contains an invalid source pin.")
    for field in _COMPATIBILITY_LOCK_FIELDS - {
        "release",
        "schema_id",
        "schema_version",
        "source_pins",
    }:
        if type(value.get(field)) is not dict:
            raise NodeSnapshotError("compatibility lock contains an invalid section.")


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = item
    return value


def _reject_nonfinite_json_number(value: str) -> object:
    raise ValueError(f"non-finite JSON number is forbidden: {value}")


def _require_canonical_json_value(value: object, *, depth: int) -> None:
    if depth > 128:
        raise ValueError("JSON depth exceeds its limit")
    if value is None or type(value) in {bool, str}:
        return
    if type(value) is int:
        if not -(2**63) <= value <= 2**63 - 1:
            raise ValueError("JSON integer exceeds its signed 64-bit limit")
        return
    if type(value) is list:
        for item in value:
            _require_canonical_json_value(item, depth=depth + 1)
        return
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError("JSON object key is invalid")
            _require_canonical_json_value(item, depth=depth + 1)
        return
    raise ValueError("JSON value type is unsupported")


def _joined_path(root: Path, relative_path: str) -> Path:
    return root.joinpath(*PurePosixPath(relative_path).parts)


def _path_depth(relative_path: str) -> int:
    return len(PurePosixPath(relative_path).parts)


def _write_all(descriptor: int, content: bytes) -> None:
    view = memoryview(content)
    written = 0
    while written < len(view):
        count = os.write(descriptor, view[written:])
        if count <= 0:
            raise NodeSnapshotError("snapshot file write made no progress.")
        written += count


def _fsync_directory(path: Path) -> None:
    descriptor = _open_directory(path)
    try:
        try:
            os.fsync(descriptor)
        except OSError as exc:
            unsupported = {
                errno.EINVAL,
                getattr(errno, "ENOTSUP", None),
                getattr(errno, "EOPNOTSUPP", None),
            }
            if exc.errno not in unsupported:
                raise
    finally:
        os.close(descriptor)


def _fsync_published_parent(path: Path, *, subject: str) -> None:
    try:
        _fsync_directory(path)
    except (OSError, NodeSnapshotError) as exc:
        raise NodeSnapshotError(
            f"{subject} was published but parent-directory durability is unknown; verify it."
        ) from exc


def _discard_private_stage(path: Path) -> None:
    with suppress(OSError):
        if path.is_dir() and not path.is_symlink():
            path.chmod(SNAPSHOT_ROOT_MODE)
            for directory, child_directories, _files in os.walk(path):
                Path(directory).chmod(SNAPSHOT_ROOT_MODE)
                for child in child_directories:
                    (Path(directory) / child).chmod(SNAPSHOT_ROOT_MODE)
        shutil.rmtree(path)


def _utc_timestamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
