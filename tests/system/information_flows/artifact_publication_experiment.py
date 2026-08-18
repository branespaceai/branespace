"""Test-only sink for an approved construction-flow artifact set.

This package-excluded experiment materializes content-addressed bytes into a
new disposable publication leaf.  It is not a ``core.artifact`` publication
implementation, durable artifact truth, or authority under ADR-065.  Its input
contains no original staging-tree path, and a withheld flow result is rejected
before any filesystem work.
"""

from __future__ import annotations

import ctypes
import errno
import hashlib
import json
import os
import secrets
import stat
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import NoReturn

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.substrate.objects import ObjectId
from tests.system.information_flows.artifact_flow_experiment import (
    ArtifactEntry,
    ArtifactFlowResult,
    ArtifactSetSubject,
)

_PRIVATE_DIRECTORY_MODE = 0o700
_PRIVATE_FILE_MODE = 0o600
_PRIVATE_EXECUTABLE_MODE = 0o700
_MAX_FILES = 128
_MAX_DIRECTORIES = 128
_MAX_TREE_ENTRIES = 256
_MAX_DEPTH = 16
_MAX_PATH_BYTES = 512
_MAX_FILE_BYTES = 1_048_576
_MAX_TOTAL_BYTES = 4_194_304
_MAX_LEAF_NAME_BYTES = 128
_STAGE_ALLOCATION_ATTEMPTS = 128
_READ_CHUNK_BYTES = 65_536


class ArtifactPublicationError(RuntimeError):
    """Fail-closed error carrying only a test vocabulary reason code."""

    def __init__(self, reason_code: str) -> None:
        self.reason_code = reason_code
        super().__init__(reason_code)


@dataclass(frozen=True, slots=True, repr=False)
class _LoadedEntry:
    entry: ArtifactEntry
    content: bytes


def publish_approved_artifact_set(
    *,
    flow_result: ArtifactFlowResult,
    object_store: LocalObjectStore,
    publication_parent: Path,
    leaf_name: str,
) -> Path:
    """Atomically materialize one approved set under an absent private leaf.

    The caller owns ``publication_parent`` and must have created it with mode
    ``0700``.  Publication is supported only when the host exposes a native
    atomic no-replace directory rename.  A failure observed after that rename
    is reported as ``publication_outcome_unknown`` without rollback or retry.
    """

    subject = _approved_subject(flow_result)
    if type(object_store) is not LocalObjectStore:
        _reject("object_store_invalid")
    _validate_leaf_name(leaf_name)
    loaded = _load_and_validate_subject(subject, object_store)
    rename_function, rename_flag = _atomic_rename_primitive()

    parent_descriptor = _open_private_parent(publication_parent)
    stage_name: str | None = None
    stage_descriptor: int | None = None
    stage_identity: tuple[int, int] | None = None
    active_name: str | None = None
    rename_attempted = False
    renamed = False
    complete = False
    try:
        _require_absent_leaf(parent_descriptor, leaf_name)
        stage_name, stage_descriptor, stage_identity = _allocate_stage(
            parent_descriptor,
            leaf_name,
        )
        active_name = stage_name
        for item in loaded:
            _write_entry(stage_descriptor, item)
        os.fsync(stage_descriptor)
        _verify_parent_custody(publication_parent, parent_descriptor)

        rename_attempted = True
        published = _rename_no_replace(
            parent_descriptor=parent_descriptor,
            source_name=stage_name,
            destination_name=leaf_name,
            function=rename_function,
            flag=rename_flag,
        )
        if not published:
            rename_attempted = False
            _reject("publication_target_exists")
        renamed = True
        rename_attempted = False
        active_name = leaf_name
        _verify_published_identity(
            parent_descriptor=parent_descriptor,
            leaf_name=leaf_name,
            stage_descriptor=stage_descriptor,
            stage_identity=stage_identity,
        )
        os.fsync(parent_descriptor)
        _verify_parent_custody(publication_parent, parent_descriptor)
        complete = True
        return publication_parent / leaf_name
    except ArtifactPublicationError:
        if rename_attempted or renamed:
            raise ArtifactPublicationError("publication_outcome_unknown") from None
        raise
    except OSError, UnicodeError, ValueError:
        if rename_attempted or renamed:
            raise ArtifactPublicationError("publication_outcome_unknown") from None
        raise ArtifactPublicationError("artifact_publication_failed") from None
    except BaseException:
        if rename_attempted or renamed:
            raise ArtifactPublicationError("publication_outcome_unknown") from None
        raise
    finally:
        if (
            not complete
            and not rename_attempted
            and not renamed
            and active_name is not None
            and stage_descriptor is not None
        ):
            _discard_owned_stage(
                parent_descriptor=parent_descriptor,
                name=active_name,
                descriptor=stage_descriptor,
                identity=stage_identity,
            )
        _close_descriptor(stage_descriptor)
        _close_descriptor(parent_descriptor)


def _approved_subject(flow_result: ArtifactFlowResult) -> ArtifactSetSubject:
    if type(flow_result) is not ArtifactFlowResult:
        _reject("artifact_flow_result_invalid")
    if flow_result.state != "approved" or flow_result.approved_artifacts is None:
        _reject("artifact_flow_result_withheld")
    if type(flow_result.approved_artifacts) is not ArtifactSetSubject:
        _reject("artifact_flow_result_invalid")
    return flow_result.approved_artifacts


def _load_and_validate_subject(
    subject: ArtifactSetSubject,
    object_store: LocalObjectStore,
) -> tuple[_LoadedEntry, ...]:
    entries = subject.entries
    if type(entries) is not tuple or not entries or len(entries) > _MAX_FILES:
        _reject("artifact_subject_invalid")
    if any(type(entry) is not ArtifactEntry for entry in entries):
        _reject("artifact_subject_invalid")
    relative_paths = tuple(entry.relative_path for entry in entries)
    if any(type(path) is not str for path in relative_paths) or relative_paths != tuple(
        sorted(relative_paths)
    ):
        _reject("artifact_subject_invalid")

    seen_paths: set[str] = set()
    portable_components: dict[tuple[str, ...], tuple[str, ...]] = {}
    directories: set[tuple[str, ...]] = set()
    total_bytes = 0
    loaded: list[_LoadedEntry] = []
    for entry in entries:
        parts = _validate_relative_path(entry.relative_path)
        if entry.relative_path in seen_paths:
            _reject("artifact_subject_invalid")
        seen_paths.add(entry.relative_path)
        for depth in range(1, len(parts) + 1):
            prefix = parts[:depth]
            portable = tuple(unicodedata.normalize("NFC", part).casefold() for part in prefix)
            prior = portable_components.setdefault(portable, prefix)
            if prior != prefix:
                _reject("artifact_path_collision")
        for depth in range(1, len(parts)):
            prefix = parts[:depth]
            if "/".join(prefix) in seen_paths:
                _reject("artifact_path_collision")
            directories.add(prefix)

        if type(entry.content_kind) is not str or entry.content_kind not in {
            "text.utf8",
            "binary.opaque",
        }:
            _reject("artifact_subject_invalid")
        if (
            type(entry.size_bytes) is not int
            or not 0 <= entry.size_bytes <= _MAX_FILE_BYTES
            or type(entry.object_id) is not str
            or type(entry.executable) is not bool
        ):
            _reject("artifact_subject_invalid")
        total_bytes += entry.size_bytes
        if (
            total_bytes > _MAX_TOTAL_BYTES
            or len(directories) + 1 > _MAX_DIRECTORIES
            or len(entries) + len(directories) > _MAX_TREE_ENTRIES
        ):
            _reject("artifact_subject_over_limit")

        try:
            object_id = ObjectId(entry.object_id)
            content = object_store.get(object_id)
        except OSError, TypeError, ValueError:
            raise ArtifactPublicationError("artifact_object_invalid") from None
        if (
            type(content) is not bytes
            or len(content) != entry.size_bytes
            or ObjectId.from_bytes(content) != object_id
        ):
            _reject("artifact_object_invalid")
        if entry.content_kind == "text.utf8":
            try:
                content.decode("utf-8", errors="strict")
            except UnicodeError:
                raise ArtifactPublicationError("artifact_object_invalid") from None
        loaded.append(_LoadedEntry(entry, content))

    file_paths = set(seen_paths)
    if any("/".join(directory) in file_paths for directory in directories):
        _reject("artifact_path_collision")
    expected_digest = hashlib.sha256(
        json.dumps(
            [
                [
                    entry.relative_path,
                    entry.content_kind,
                    entry.object_id,
                    entry.size_bytes,
                    entry.executable,
                ]
                for entry in entries
            ],
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    if type(subject.set_digest) is not str or subject.set_digest != expected_digest:
        _reject("artifact_set_digest_mismatch")
    return tuple(loaded)


def _validate_relative_path(value: str) -> tuple[str, ...]:
    if type(value) is not str or not value or "\\" in value or "\x00" in value:
        _reject("artifact_path_invalid")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or path.as_posix() != value
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        _reject("artifact_path_invalid")
    try:
        encoded = value.encode("utf-8")
    except UnicodeError:
        raise ArtifactPublicationError("artifact_path_invalid") from None
    if len(path.parts) > _MAX_DEPTH or len(encoded) > _MAX_PATH_BYTES:
        _reject("artifact_path_over_limit")
    return path.parts


def _validate_leaf_name(value: str) -> None:
    if (
        type(value) is not str
        or value in {"", ".", ".."}
        or "/" in value
        or "\\" in value
        or "\x00" in value
    ):
        _reject("publication_leaf_invalid")
    try:
        encoded = value.encode("utf-8")
    except UnicodeError:
        raise ArtifactPublicationError("publication_leaf_invalid") from None
    if len(encoded) > _MAX_LEAF_NAME_BYTES:
        _reject("publication_leaf_invalid")


def _open_private_parent(path: Path) -> int:
    if not isinstance(path, Path) or not path.is_absolute():
        _reject("publication_parent_invalid")
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor: int | None = None
    try:
        before = os.stat(path, follow_symlinks=False)
        descriptor = os.open(path, flags)
        opened = os.fstat(descriptor)
    except OSError:
        if descriptor is not None:
            os.close(descriptor)
        raise ArtifactPublicationError("publication_parent_invalid") from None
    if (
        not stat.S_ISDIR(before.st_mode)
        or stat.S_ISLNK(before.st_mode)
        or _identity(before) != _identity(opened)
        or stat.S_IMODE(opened.st_mode) != _PRIVATE_DIRECTORY_MODE
    ):
        os.close(descriptor)
        _reject("publication_parent_invalid")
    return descriptor


def _require_absent_leaf(parent_descriptor: int, leaf_name: str) -> None:
    try:
        os.stat(leaf_name, dir_fd=parent_descriptor, follow_symlinks=False)
    except FileNotFoundError:
        return
    except OSError:
        _reject("publication_target_invalid")
    _reject("publication_target_exists")


def _verify_parent_custody(path: Path, descriptor: int) -> None:
    try:
        named = os.stat(path, follow_symlinks=False)
        opened = os.fstat(descriptor)
    except OSError:
        _reject("publication_parent_changed")
    if (
        _identity(named) != _identity(opened)
        or not stat.S_ISDIR(named.st_mode)
        or stat.S_IMODE(named.st_mode) != _PRIVATE_DIRECTORY_MODE
    ):
        _reject("publication_parent_changed")


def _allocate_stage(
    parent_descriptor: int,
    leaf_name: str,
) -> tuple[str, int, tuple[int, int]]:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    for _ in range(_STAGE_ALLOCATION_ATTEMPTS):
        name = f".{leaf_name}.flow-stage-{secrets.token_hex(16)}"
        descriptor: int | None = None
        created = False
        try:
            os.mkdir(name, _PRIVATE_DIRECTORY_MODE, dir_fd=parent_descriptor)
            created = True
            descriptor = os.open(name, flags, dir_fd=parent_descriptor)
            os.fchmod(descriptor, _PRIVATE_DIRECTORY_MODE)
            status = os.fstat(descriptor)
            named = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
            if (
                _identity(status) != _identity(named)
                or not stat.S_ISDIR(status.st_mode)
                or stat.S_IMODE(status.st_mode) != _PRIVATE_DIRECTORY_MODE
            ):
                _reject("publication_stage_invalid")
            return name, descriptor, _identity(status)
        except FileExistsError:
            continue
        except ArtifactPublicationError:
            _discard_empty_stage(parent_descriptor, name, descriptor, created)
            raise
        except OSError:
            _discard_empty_stage(parent_descriptor, name, descriptor, created)
            raise ArtifactPublicationError("publication_stage_invalid") from None
    _reject("publication_stage_invalid")


def _write_entry(stage_descriptor: int, loaded: _LoadedEntry) -> None:
    parts = PurePosixPath(loaded.entry.relative_path).parts
    parent_descriptor = stage_descriptor
    opened_directories: list[int] = []
    try:
        for component in parts[:-1]:
            descriptor = _open_or_create_private_directory(parent_descriptor, component)
            opened_directories.append(descriptor)
            parent_descriptor = descriptor
        _write_private_file(parent_descriptor, parts[-1], loaded)
        os.fsync(parent_descriptor)
    finally:
        for descriptor in reversed(opened_directories):
            os.close(descriptor)


def _open_or_create_private_directory(parent_descriptor: int, name: str) -> int:
    try:
        os.mkdir(name, _PRIVATE_DIRECTORY_MODE, dir_fd=parent_descriptor)
        os.fsync(parent_descriptor)
    except FileExistsError:
        pass
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(name, flags, dir_fd=parent_descriptor)
    os.fchmod(descriptor, _PRIVATE_DIRECTORY_MODE)
    status = os.fstat(descriptor)
    named = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
    if (
        _identity(status) != _identity(named)
        or not stat.S_ISDIR(status.st_mode)
        or stat.S_IMODE(status.st_mode) != _PRIVATE_DIRECTORY_MODE
    ):
        os.close(descriptor)
        _reject("publication_directory_invalid")
    return descriptor


def _write_private_file(
    parent_descriptor: int,
    name: str,
    loaded: _LoadedEntry,
) -> None:
    mode = _PRIVATE_EXECUTABLE_MODE if loaded.entry.executable else _PRIVATE_FILE_MODE
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(name, flags, mode, dir_fd=parent_descriptor)
    try:
        os.fchmod(descriptor, mode)
        remaining = memoryview(loaded.content)
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise OSError("artifact publication write made no progress")
            remaining = remaining[written:]
        os.fsync(descriptor)
        status = os.fstat(descriptor)
        named = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        if (
            not stat.S_ISREG(status.st_mode)
            or status.st_nlink != 1
            or status.st_size != loaded.entry.size_bytes
            or stat.S_IMODE(status.st_mode) != mode
            or _identity(named) != _identity(status)
        ):
            _reject("publication_file_invalid")
        os.lseek(descriptor, 0, os.SEEK_SET)
        materialized = _read_exact(descriptor, loaded.entry.size_bytes)
        if (
            materialized != loaded.content
            or ObjectId.from_bytes(materialized).value != loaded.entry.object_id
        ):
            _reject("publication_file_invalid")
    finally:
        os.close(descriptor)


def _read_exact(descriptor: int, expected_size: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = os.read(descriptor, min(_READ_CHUNK_BYTES, expected_size - size + 1))
        if not chunk:
            break
        size += len(chunk)
        if size > expected_size:
            _reject("publication_file_invalid")
        chunks.append(chunk)
    if size != expected_size:
        _reject("publication_file_invalid")
    return b"".join(chunks)


def _atomic_rename_primitive() -> tuple[ctypes._CFuncPtr, int]:
    try:
        library = ctypes.CDLL(None, use_errno=True)
    except OSError:
        raise ArtifactPublicationError("atomic_publication_unavailable") from None
    if sys.platform == "darwin":
        function = getattr(library, "renameatx_np", None)
        flag = 0x00000004  # RENAME_EXCL
    elif sys.platform.startswith("linux"):
        function = getattr(library, "renameat2", None)
        flag = 0x00000001  # RENAME_NOREPLACE
    else:
        function = None
        flag = 0
    if function is None:
        _reject("atomic_publication_unavailable")
    function.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    function.restype = ctypes.c_int
    return function, flag


def _rename_no_replace(
    *,
    parent_descriptor: int,
    source_name: str,
    destination_name: str,
    function: ctypes._CFuncPtr,
    flag: int,
) -> bool:
    result = function(
        parent_descriptor,
        os.fsencode(source_name),
        parent_descriptor,
        os.fsencode(destination_name),
        flag,
    )
    if result == 0:
        return True
    error_number = ctypes.get_errno()
    if error_number == errno.EEXIST:
        return False
    raise ArtifactPublicationError("atomic_publication_failed") from OSError(
        error_number,
        os.strerror(error_number),
    )


def _verify_published_identity(
    *,
    parent_descriptor: int,
    leaf_name: str,
    stage_descriptor: int,
    stage_identity: tuple[int, int],
) -> None:
    opened = os.fstat(stage_descriptor)
    named = os.stat(leaf_name, dir_fd=parent_descriptor, follow_symlinks=False)
    if (
        _identity(opened) != stage_identity
        or _identity(named) != stage_identity
        or not stat.S_ISDIR(named.st_mode)
        or stat.S_IMODE(named.st_mode) != _PRIVATE_DIRECTORY_MODE
    ):
        _reject("published_artifact_identity_invalid")


def _discard_owned_stage(
    *,
    parent_descriptor: int,
    name: str,
    descriptor: int,
    identity: tuple[int, int] | None,
) -> None:
    if identity is None:
        return
    try:
        named = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        if _identity(named) != identity or _identity(os.fstat(descriptor)) != identity:
            return
        _discard_directory_contents(descriptor)
        named = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        if _identity(named) == identity:
            os.rmdir(name, dir_fd=parent_descriptor)
            os.fsync(parent_descriptor)
    except OSError:
        return


def _discard_empty_stage(
    parent_descriptor: int,
    name: str,
    descriptor: int | None,
    created: bool,
) -> None:
    if descriptor is not None:
        os.close(descriptor)
    if not created:
        return
    try:
        status = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        if stat.S_ISDIR(status.st_mode) and not stat.S_ISLNK(status.st_mode):
            os.rmdir(name, dir_fd=parent_descriptor)
            os.fsync(parent_descriptor)
    except OSError:
        return


def _discard_directory_contents(descriptor: int) -> None:
    for name in os.listdir(descriptor):
        status = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        if stat.S_ISDIR(status.st_mode) and not stat.S_ISLNK(status.st_mode):
            flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
            flags |= getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
            child = os.open(name, flags, dir_fd=descriptor)
            try:
                if _identity(os.fstat(child)) != _identity(status):
                    return
                _discard_directory_contents(child)
            finally:
                os.close(child)
            current = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if _identity(current) != _identity(status):
                return
            os.rmdir(name, dir_fd=descriptor)
        else:
            current = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if _identity(current) != _identity(status):
                return
            os.unlink(name, dir_fd=descriptor)


def _identity(value: os.stat_result) -> tuple[int, int]:
    return value.st_dev, value.st_ino


def _close_descriptor(descriptor: int | None) -> None:
    if descriptor is None:
        return
    try:
        os.close(descriptor)
    except OSError:
        return


def _reject(reason_code: str) -> NoReturn:
    raise ArtifactPublicationError(reason_code)
