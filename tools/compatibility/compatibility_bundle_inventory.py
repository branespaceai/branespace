"""Descriptor-anchored exact inventory for private compatibility bundles."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from tools.compatibility.compatibility_primitives import (
    MAX_RELEASE_FILE_BYTES,
    CompatibilityLockError,
)

_SAFE_PATH_PATTERN = re.compile(r"[A-Za-z0-9._+/-]+")
_MAX_DEPTH = 64
_MAX_AGGREGATE_BYTES = 512 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class TreeEntry:
    """One exact directory or regular-file state captured through descriptors."""

    relative: str
    kind: str
    device: int
    inode: int
    mode: int
    uid: int
    gid: int
    links: int
    size: int
    mtime_ns: int
    ctime_ns: int
    flags: int
    sha256: bytes = b""
    contents: bytes = b""


@dataclass(frozen=True, slots=True)
class ExactTreeSnapshot:
    """Immutable exact tree state, including descriptor-read file bytes."""

    entries: tuple[TreeEntry, ...]

    def file_bytes(self) -> dict[str, bytes]:
        return dict(
            sorted(
                (
                    (entry.relative, entry.contents)
                    for entry in self.entries
                    if entry.kind == "file"
                ),
                key=lambda item: item[0],
            )
        )

    def directory_paths(self) -> frozenset[str]:
        return frozenset(
            entry.relative for entry in self.entries if entry.kind == "directory" and entry.relative
        )

    def subtree_files(self, relative: str) -> dict[str, bytes]:
        prefix = _safe_relative(relative)
        directory = next(
            (
                entry
                for entry in self.entries
                if entry.kind == "directory" and entry.relative == prefix
            ),
            None,
        )
        if directory is None:
            raise CompatibilityLockError("release bundle catalog directory is unavailable")
        marker = f"{prefix}/"
        return {
            path.removeprefix(marker): contents
            for path, contents in self.file_bytes().items()
            if path.startswith(marker)
        }


@dataclass(slots=True)
class _ScanState:
    entries: list[TreeEntry]
    seen_inodes: set[tuple[int, int]]
    collision_keys: set[str]
    root_device: int
    max_files: int
    file_count: int = 0
    aggregate_bytes: int = 0


class BoundPrivateTree:
    """Keep a private tree and its parent/name binding open during verification."""

    def __init__(
        self,
        *,
        root: Path,
        parent: Path,
        parent_descriptor: int,
        root_descriptor: int,
        parent_binding: tuple[int, ...],
        root_binding: tuple[int, ...],
        max_files: int,
    ) -> None:
        self.root = root
        self._parent = parent
        self._parent_descriptor = parent_descriptor
        self._root_descriptor = root_descriptor
        self._parent_binding = parent_binding
        self._root_binding = root_binding
        self._max_files = max_files
        self._closed = False

    @classmethod
    def open(cls, root: Path, *, max_files: int) -> BoundPrivateTree:
        """Open one canonical root through its stable parent descriptor."""

        try:
            absolute = root.expanduser().absolute()
            resolved = root.expanduser().resolve(strict=True)
        except OSError as exc:
            raise CompatibilityLockError("release material root is unavailable") from exc
        if absolute != resolved or resolved.parent == resolved:
            raise CompatibilityLockError("release material root must be canonical")
        parent_descriptor = _open_directory(resolved.parent, label="release material parent")
        root_descriptor = -1
        try:
            parent_status = os.fstat(parent_descriptor)
            named_parent = resolved.parent.lstat()
            parent_binding = _directory_binding(parent_status)
            if parent_binding != _directory_binding(named_parent):
                raise CompatibilityLockError("release material parent binding changed")
            root_descriptor = _open_directory_at(
                parent_descriptor,
                resolved.name,
                label="release material root",
            )
            opened_root = os.fstat(root_descriptor)
            named_root = os.stat(
                resolved.name,
                dir_fd=parent_descriptor,
                follow_symlinks=False,
            )
            _validate_directory(opened_root, root_device=parent_status.st_dev)
            if stat.S_IMODE(opened_root.st_mode) != 0o700:
                raise CompatibilityLockError("release material root must have mode 0700")
            root_binding = _stable_metadata(opened_root)
            if root_binding != _stable_metadata(named_root):
                raise CompatibilityLockError("release material root binding changed")
            return cls(
                root=resolved,
                parent=resolved.parent,
                parent_descriptor=parent_descriptor,
                root_descriptor=root_descriptor,
                parent_binding=parent_binding,
                root_binding=root_binding,
                max_files=max_files,
            )
        except OSError, CompatibilityLockError:
            if root_descriptor >= 0:
                os.close(root_descriptor)
            os.close(parent_descriptor)
            raise

    def __enter__(self) -> BoundPrivateTree:
        return self

    def __exit__(self, *_exception: object) -> None:
        self.close()

    def close(self) -> None:
        if not self._closed:
            os.close(self._root_descriptor)
            os.close(self._parent_descriptor)
            self._closed = True

    def snapshot(self) -> ExactTreeSnapshot:
        """Capture bytes and metadata, rejecting any in-scan tree change."""

        self._require_open()
        self._validate_named_binding()
        root_status = os.fstat(self._root_descriptor)
        _validate_directory(root_status, root_device=root_status.st_dev)
        if stat.S_IMODE(root_status.st_mode) != 0o700:
            raise CompatibilityLockError("release material root must have mode 0700")
        state = _ScanState(
            entries=[],
            seen_inodes=set(),
            collision_keys=set(),
            root_device=root_status.st_dev,
            max_files=self._max_files,
        )
        _scan_directory(
            self._root_descriptor,
            relative=PurePosixPath("."),
            state=state,
            is_root=True,
        )
        self._validate_named_binding()
        snapshot = ExactTreeSnapshot(tuple(state.entries))
        _reject_empty_directories(snapshot)
        return snapshot

    def assert_current(self, expected: ExactTreeSnapshot) -> None:
        """Require a complete second snapshot to retain exact identity and bytes."""

        if self.snapshot() != expected:
            raise CompatibilityLockError(
                "release material changed during verification and no longer matches SHA256SUMS"
            )

    def _validate_named_binding(self) -> None:
        try:
            if _directory_binding(os.fstat(self._parent_descriptor)) != self._parent_binding:
                raise CompatibilityLockError("release material parent binding changed")
            if _directory_binding(self._parent.lstat()) != self._parent_binding:
                raise CompatibilityLockError("release material parent path changed")
            opened = os.fstat(self._root_descriptor)
            named = os.stat(
                self.root.name,
                dir_fd=self._parent_descriptor,
                follow_symlinks=False,
            )
            path_named = self.root.lstat()
        except OSError as exc:
            raise CompatibilityLockError("release material root binding is unavailable") from exc
        if (
            _stable_metadata(opened) != self._root_binding
            or _stable_metadata(named) != self._root_binding
            or _stable_metadata(path_named) != self._root_binding
        ):
            raise CompatibilityLockError("release material root binding changed")

    def _require_open(self) -> None:
        if self._closed:
            raise CompatibilityLockError("release material root is closed")


def _scan_directory(
    descriptor: int,
    *,
    relative: PurePosixPath,
    state: _ScanState,
    is_root: bool,
) -> TreeEntry:
    if not is_root and len(relative.parts) > _MAX_DEPTH:
        raise CompatibilityLockError("release material exceeds the directory depth limit")
    initial = os.fstat(descriptor)
    _validate_directory(initial, root_device=state.root_device)
    if stat.S_IMODE(initial.st_mode) != 0o700:
        raise CompatibilityLockError("release material contains an unsafe directory")
    relative_text = "" if is_root else _safe_relative(relative.as_posix())
    record = _entry(relative_text, "directory", initial)
    _remember_inode(record, state)
    state.entries.append(record)
    if len(state.entries) > state.max_files * 2 + 1:
        raise CompatibilityLockError("release material exceeds its bounded inventory")
    names = _directory_names(descriptor)
    for name in names:
        child = PurePosixPath(name) if is_root else relative / name
        child_text = _safe_relative(child.as_posix())
        _remember_path(child_text, state)
        try:
            named = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        except OSError as exc:
            raise CompatibilityLockError("release material entry is unavailable") from exc
        if stat.S_ISDIR(named.st_mode):
            _validate_directory(named, root_device=state.root_device)
            child_descriptor = _open_directory_at(
                descriptor,
                name,
                label="release material directory",
            )
            try:
                opened = os.fstat(child_descriptor)
                if _stable_metadata(opened) != _stable_metadata(named):
                    raise CompatibilityLockError("release material directory changed")
                child_record = _scan_directory(
                    child_descriptor,
                    relative=child,
                    state=state,
                    is_root=False,
                )
                final = os.fstat(child_descriptor)
                current = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                if _stable_metadata(final) != _stable_metadata(child_record) or _stable_metadata(
                    current
                ) != _stable_metadata(child_record):
                    raise CompatibilityLockError("release material directory changed")
            finally:
                os.close(child_descriptor)
            continue
        if not stat.S_ISREG(named.st_mode):
            raise CompatibilityLockError("release material contains a special entry")
        file_record = _read_regular_file(descriptor, name, child_text, named, state)
        _remember_inode(file_record, state)
        state.entries.append(file_record)
        if len(state.entries) > state.max_files * 2 + 1:
            raise CompatibilityLockError("release material exceeds its bounded inventory")
    if _directory_names(descriptor) != names:
        raise CompatibilityLockError("release material inventory changed during verification")
    final = os.fstat(descriptor)
    if _stable_metadata(final) != _stable_metadata(record):
        raise CompatibilityLockError("release material directory changed during verification")
    return record


def _read_regular_file(
    parent_descriptor: int,
    name: str,
    relative: str,
    named: os.stat_result,
    state: _ScanState,
) -> TreeEntry:
    descriptor = _open_regular_file_at(parent_descriptor, name)
    try:
        initial = os.fstat(descriptor)
        _validate_regular(initial, root_device=state.root_device)
        if _stable_metadata(initial) != _stable_metadata(named):
            raise CompatibilityLockError("release material file changed")
        state.file_count += 1
        state.aggregate_bytes += initial.st_size
        if state.file_count > state.max_files or state.aggregate_bytes > _MAX_AGGREGATE_BYTES:
            raise CompatibilityLockError("release material exceeds its bounded inventory")
        contents = _descriptor_bytes(descriptor, initial)
        final = os.fstat(descriptor)
        current = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        if _stable_metadata(final) != _stable_metadata(initial) or _stable_metadata(
            current
        ) != _stable_metadata(initial):
            raise CompatibilityLockError("release material file changed during verification")
        return _entry(
            relative,
            "file",
            final,
            sha256=hashlib.sha256(contents).digest(),
            contents=contents,
        )
    except OSError as exc:
        raise CompatibilityLockError("release material file is unavailable") from exc
    finally:
        os.close(descriptor)


def _descriptor_bytes(descriptor: int, initial: os.stat_result) -> bytes:
    if not 0 <= initial.st_size <= MAX_RELEASE_FILE_BYTES:
        raise CompatibilityLockError("release material file exceeds its size limit")
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(descriptor, min(1024 * 1024, MAX_RELEASE_FILE_BYTES + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > MAX_RELEASE_FILE_BYTES:
            raise CompatibilityLockError("release material file exceeds its size limit")
    if total != initial.st_size:
        raise CompatibilityLockError("release material file changed during verification")
    return b"".join(chunks)


def _reject_empty_directories(snapshot: ExactTreeSnapshot) -> None:
    files = snapshot.file_bytes()
    implied = {
        parent.as_posix()
        for relative in files
        for parent in PurePosixPath(relative).parents
        if parent != PurePosixPath(".")
    }
    if snapshot.directory_paths() != implied:
        raise CompatibilityLockError("release material contains an unaccounted directory")


def _validate_directory(status: os.stat_result, *, root_device: int) -> None:
    if (
        not stat.S_ISDIR(status.st_mode)
        or status.st_dev != root_device
        or status.st_uid != os.geteuid()
        or stat.S_IMODE(status.st_mode) != 0o700
        or status.st_nlink < 1
        or int(getattr(status, "st_flags", 0)) != 0
    ):
        raise CompatibilityLockError("release material contains an unsafe directory")


def _validate_regular(status: os.stat_result, *, root_device: int) -> None:
    if (
        not stat.S_ISREG(status.st_mode)
        or status.st_dev != root_device
        or status.st_uid != os.geteuid()
        or stat.S_IMODE(status.st_mode) != 0o600
        or status.st_nlink != 1
        or int(getattr(status, "st_flags", 0)) != 0
        or not 0 <= status.st_size <= MAX_RELEASE_FILE_BYTES
    ):
        raise CompatibilityLockError("release material contains an unsafe regular file")


def _remember_inode(record: TreeEntry, state: _ScanState) -> None:
    identity = record.device, record.inode
    if identity in state.seen_inodes:
        raise CompatibilityLockError("release material repeats a filesystem object")
    state.seen_inodes.add(identity)


def _remember_path(relative: str, state: _ScanState) -> None:
    collision_key = unicodedata.normalize("NFC", relative).casefold()
    if collision_key in state.collision_keys:
        raise CompatibilityLockError("release material contains a path spelling collision")
    state.collision_keys.add(collision_key)


def _safe_relative(value: str) -> str:
    try:
        value.encode("ascii")
    except UnicodeError as exc:
        raise CompatibilityLockError("release material path must be canonical ASCII") from exc
    path = PurePosixPath(value)
    if (
        not value
        or _SAFE_PATH_PATTERN.fullmatch(value) is None
        or unicodedata.normalize("NFC", value) != value
        or value != path.as_posix()
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise CompatibilityLockError("release material path is unsafe")
    return value


def _directory_names(descriptor: int) -> tuple[str, ...]:
    try:
        names = os.listdir(descriptor)
    except OSError as exc:
        raise CompatibilityLockError("release material inventory is unavailable") from exc
    if any(type(name) is not str or name in {"", ".", ".."} for name in names):
        raise CompatibilityLockError("release material contains an unsafe entry name")
    return tuple(sorted(names, key=os.fsencode))


def _open_directory(path: Path, *, label: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise CompatibilityLockError(f"{label} is unavailable") from exc
    if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise CompatibilityLockError(f"{label} is not a directory")
    return descriptor


def _open_directory_at(parent: int, name: str, *, label: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=parent)
    except OSError as exc:
        raise CompatibilityLockError(f"{label} is unavailable") from exc
    if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise CompatibilityLockError(f"{label} is not a directory")
    return descriptor


def _open_regular_file_at(parent: int, name: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=parent)
    except OSError as exc:
        raise CompatibilityLockError("release material file is unavailable") from exc
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise CompatibilityLockError("release material file is not regular")
    return descriptor


def _entry(
    relative: str,
    kind: str,
    status: os.stat_result,
    *,
    sha256: bytes = b"",
    contents: bytes = b"",
) -> TreeEntry:
    return TreeEntry(
        relative=relative,
        kind=kind,
        device=status.st_dev,
        inode=status.st_ino,
        mode=stat.S_IMODE(status.st_mode),
        uid=status.st_uid,
        gid=status.st_gid,
        links=status.st_nlink,
        size=status.st_size,
        mtime_ns=status.st_mtime_ns,
        ctime_ns=status.st_ctime_ns,
        flags=int(getattr(status, "st_flags", 0)),
        sha256=sha256,
        contents=contents,
    )


def _stable_metadata(value: os.stat_result | TreeEntry) -> tuple[int, ...]:
    if isinstance(value, TreeEntry):
        return (
            value.device,
            value.inode,
            value.mode,
            value.uid,
            value.gid,
            value.links,
            value.size,
            value.mtime_ns,
            value.ctime_ns,
            value.flags,
        )
    return (
        value.st_dev,
        value.st_ino,
        stat.S_IMODE(value.st_mode),
        value.st_uid,
        value.st_gid,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
        int(getattr(value, "st_flags", 0)),
    )


def _directory_binding(status: os.stat_result) -> tuple[int, ...]:
    if not stat.S_ISDIR(status.st_mode):
        raise CompatibilityLockError("release material parent is not a directory")
    return (
        status.st_dev,
        status.st_ino,
        stat.S_IMODE(status.st_mode),
        status.st_uid,
        status.st_gid,
        int(getattr(status, "st_flags", 0)),
    )
