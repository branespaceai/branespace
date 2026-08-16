"""Bounded private-tree capture for the test-only artifact-flow experiment."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore

_MAX_FILES = 128
_MAX_DIRECTORIES = 128
_MAX_TREE_ENTRIES = 256
_MAX_DEPTH = 16
_MAX_PATH_BYTES = 512
_MAX_FILE_BYTES = 1_048_576
_MAX_TOTAL_BYTES = 4_194_304
_READ_CHUNK_BYTES = 65_536


@dataclass(frozen=True, slots=True)
class StagedFileDeclaration:
    relative_path: str
    content_kind: str


@dataclass(frozen=True, slots=True)
class DynamicStagedCapturePolicy:
    """Test-only bounds for a producer-chosen staged-file inventory."""

    policy_id: str
    policy_revision: str
    exact_file_count: int
    content_kind: str


@dataclass(frozen=True, slots=True)
class ArtifactEntry:
    relative_path: str
    content_kind: str
    object_id: str
    size_bytes: int
    executable: bool


@dataclass(frozen=True, slots=True, repr=False)
class ArtifactSetSubject:
    entries: tuple[ArtifactEntry, ...]
    set_digest: str

    def __repr__(self) -> str:
        return f"<test artifact set entries={len(self.entries)}: content-addressed>"


def capture_staged_artifact_set(
    *,
    staging_root: Path,
    declarations: tuple[StagedFileDeclaration, ...],
    object_store: LocalObjectStore,
) -> ArtifactSetSubject:
    _validate_declarations(declarations)
    discovered, initial_identity = _discover_private_staging_tree(staging_root)
    declared = {item.relative_path: item for item in declarations}
    if set(discovered) != set(declared):
        raise ValueError("staging_inventory_mismatch")
    subject = _capture_discovered_files(
        discovered=discovered,
        content_kinds={path: item.content_kind for path, item in declared.items()},
        object_store=object_store,
    )
    _, final_identity = _discover_private_staging_tree(staging_root)
    if initial_identity != final_identity:
        raise ValueError("staging_tree_changed")
    return subject


def capture_dynamic_staged_artifact_set(
    *,
    staging_root: Path,
    policy: DynamicStagedCapturePolicy,
    object_store: LocalObjectStore,
) -> ArtifactSetSubject:
    """Capture producer-chosen names under one pre-sealed test policy."""

    _validate_dynamic_capture_policy(policy)
    discovered, initial_identity = _discover_private_staging_tree(staging_root)
    if len(discovered) != policy.exact_file_count:
        raise ValueError("staging_inventory_mismatch")
    subject = _capture_discovered_files(
        discovered=discovered,
        content_kinds={path: policy.content_kind for path in discovered},
        object_store=object_store,
    )
    _, final_identity = _discover_private_staging_tree(staging_root)
    if initial_identity != final_identity:
        raise ValueError("staging_tree_changed")
    return subject


def _discover_private_staging_tree(
    staging_root: Path,
) -> tuple[
    dict[str, tuple[os.stat_result, Path]],
    tuple[tuple[str, str, tuple[int, ...]], ...],
]:
    if not isinstance(staging_root, Path) or not staging_root.is_absolute():
        raise ValueError("staging_root_invalid")
    root_status = os.stat(staging_root, follow_symlinks=False)
    if not stat.S_ISDIR(root_status.st_mode) or stat.S_ISLNK(root_status.st_mode):
        raise ValueError("staging_root_invalid")
    if stat.S_IMODE(root_status.st_mode) & 0o077:
        raise ValueError("staging_root_not_private")

    discovered: dict[str, tuple[os.stat_result, Path]] = {}
    identities: list[tuple[str, str, tuple[int, ...]]] = [
        (".", "directory", _file_identity(root_status))
    ]
    portable_paths: set[str] = set()
    pending_directories = [(staging_root, 0)]
    directory_count = 0
    entry_count = 0
    while pending_directories:
        current, depth = pending_directories.pop()
        current_status = os.stat(current, follow_symlinks=False)
        if not stat.S_ISDIR(current_status.st_mode) or stat.S_ISLNK(current_status.st_mode):
            raise ValueError("staging_entry_unsafe")
        if stat.S_IMODE(current_status.st_mode) & 0o077:
            raise ValueError("staging_directory_not_private")
        directory_count += 1
        if directory_count > _MAX_DIRECTORIES or depth > _MAX_DEPTH:
            raise ValueError("staging_tree_over_limit")
        with os.scandir(current) as iterator:
            for directory_entry in iterator:
                entry_count += 1
                if entry_count > _MAX_TREE_ENTRIES:
                    raise ValueError("staging_tree_over_limit")
                path = Path(directory_entry.path)
                relative = path.relative_to(staging_root).as_posix()
                _validate_relative_path(relative)
                portable = unicodedata.normalize("NFC", relative).casefold()
                if portable in portable_paths:
                    raise ValueError("staging_path_collision")
                portable_paths.add(portable)
                status = directory_entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(status.st_mode):
                    if stat.S_IMODE(status.st_mode) & 0o077:
                        raise ValueError("staging_directory_not_private")
                    identities.append((relative, "directory", _file_identity(status)))
                    pending_directories.append((path, depth + 1))
                    continue
                if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1:
                    raise ValueError("staging_entry_unsafe")
                if stat.S_IMODE(status.st_mode) & 0o077:
                    raise ValueError("staging_file_not_private")
                discovered[relative] = (status, path)
                identities.append((relative, "file", _file_identity(status)))
                if len(discovered) > _MAX_FILES:
                    raise ValueError("staging_tree_over_limit")
    return discovered, tuple(sorted(identities))


def _capture_discovered_files(
    *,
    discovered: dict[str, tuple[os.stat_result, Path]],
    content_kinds: dict[str, str],
    object_store: LocalObjectStore,
) -> ArtifactSetSubject:
    if set(discovered) != set(content_kinds):
        raise ValueError("staging_inventory_mismatch")
    entries: list[ArtifactEntry] = []
    total_bytes = 0
    for relative in sorted(discovered):
        before_path, path = discovered[relative]
        content = _read_stable_regular_file(path, before_path)
        total_bytes += len(content)
        if total_bytes > _MAX_TOTAL_BYTES:
            raise ValueError("staging_tree_over_limit")
        content_kind = content_kinds[relative]
        if content_kind == "text.utf8":
            content.decode("utf-8", errors="strict")
        stored = object_store.put(content)
        entries.append(
            ArtifactEntry(
                relative_path=relative,
                content_kind=content_kind,
                object_id=stored.object_id.value,
                size_bytes=stored.size_bytes,
                executable=bool(stat.S_IMODE(before_path.st_mode) & 0o111),
            )
        )
    return _artifact_set(tuple(entries))


def _read_stable_regular_file(path: Path, before_path: os.stat_result) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError("staging_entry_unsafe")
        if _file_identity(before) != _file_identity(before_path):
            raise ValueError("staging_entry_changed")
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = os.read(descriptor, _READ_CHUNK_BYTES)
            if not chunk:
                break
            size += len(chunk)
            if size > _MAX_FILE_BYTES:
                raise ValueError("staging_file_over_limit")
            chunks.append(chunk)
        after = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    after_path = os.stat(path, follow_symlinks=False)
    if _file_identity(before) != _file_identity(after) or _file_identity(after) != _file_identity(
        after_path
    ):
        raise ValueError("staging_entry_changed")
    return b"".join(chunks)


def _artifact_set(entries: tuple[ArtifactEntry, ...]) -> ArtifactSetSubject:
    payload = [
        [
            entry.relative_path,
            entry.content_kind,
            entry.object_id,
            entry.size_bytes,
            entry.executable,
        ]
        for entry in entries
    ]
    digest = hashlib.sha256(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return ArtifactSetSubject(entries=entries, set_digest=digest)


def _validate_declarations(declarations: tuple[StagedFileDeclaration, ...]) -> None:
    if type(declarations) is not tuple or not declarations or len(declarations) > _MAX_FILES:
        raise ValueError("staged_file_declarations_invalid")
    seen: set[str] = set()
    portable: set[str] = set()
    for declaration in declarations:
        if type(declaration) is not StagedFileDeclaration:
            raise ValueError("staged_file_declarations_invalid")
        _validate_relative_path(declaration.relative_path)
        if declaration.content_kind not in {"text.utf8", "binary.opaque"}:
            raise ValueError("staged_file_content_kind_invalid")
        normalized = unicodedata.normalize("NFC", declaration.relative_path).casefold()
        if declaration.relative_path in seen or normalized in portable:
            raise ValueError("staged_file_declarations_ambiguous")
        seen.add(declaration.relative_path)
        portable.add(normalized)


def _validate_dynamic_capture_policy(policy: DynamicStagedCapturePolicy) -> None:
    if type(policy) is not DynamicStagedCapturePolicy:
        raise ValueError("dynamic_capture_policy_invalid")
    if (
        type(policy.policy_id) is not str
        or not policy.policy_id
        or type(policy.policy_revision) is not str
        or not policy.policy_revision
    ):
        raise ValueError("dynamic_capture_policy_invalid")
    if (
        type(policy.exact_file_count) is not int
        or policy.exact_file_count <= 0
        or policy.exact_file_count > _MAX_FILES
    ):
        raise ValueError("dynamic_capture_policy_invalid")
    if policy.content_kind != "text.utf8":
        raise ValueError("dynamic_capture_policy_invalid")


def _validate_relative_path(value: str) -> None:
    if type(value) is not str or not value or "\\" in value or "\x00" in value:
        raise ValueError("staged_file_path_invalid")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or path.as_posix() != value
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise ValueError("staged_file_path_invalid")
    if len(path.parts) > _MAX_DEPTH or len(value.encode("utf-8")) > _MAX_PATH_BYTES:
        raise ValueError("staged_file_path_over_limit")


def _file_identity(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )
