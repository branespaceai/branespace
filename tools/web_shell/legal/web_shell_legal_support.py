"""Descriptor-bound filesystem primitives for Web Shell legal evidence."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

MAX_INPUT_FILE_BYTES = 32 * 1024 * 1024
MAX_TREE_BYTES = 512 * 1024 * 1024
MAX_TREE_FILES = 100_000
MAX_TREE_DEPTH = 32


class LegalInputError(RuntimeError):
    """A legal-evidence input or output is unsafe, inconsistent, or incomplete."""


@dataclass(frozen=True, slots=True)
class FileRecord:
    path: str
    size: int
    sha256: str

    def as_value(self) -> dict[str, object]:
        return {"path": self.path, "sha256": self.sha256, "size": self.size}


@dataclass(frozen=True, slots=True)
class TreeCapture:
    files: tuple[FileRecord, ...]
    retained: dict[str, bytes]
    total_bytes: int
    tree_sha256: str


@dataclass(slots=True)
class CaptureBudget:
    maximum_files: int = MAX_TREE_FILES
    maximum_bytes: int = MAX_TREE_BYTES
    files: int = 0
    total_bytes: int = 0

    def charge(self, size: int, *, role: str) -> None:
        self.files += 1
        self.total_bytes += size
        if self.files > self.maximum_files or self.total_bytes > self.maximum_bytes:
            raise LegalInputError(f"{role} exceeds its bounded file inventory")


def canonical_json_bytes(value: object) -> bytes:
    return (
        json.dumps(
            value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
        )
        + "\n"
    ).encode("utf-8")


def digest(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"


def record_tree_digest(records: tuple[FileRecord, ...]) -> str:
    return digest(canonical_json_bytes([record.as_value() for record in records]))


def strict_json(contents: bytes, *, role: str) -> dict[str, object]:
    def pairs(values: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in values:
            if key in result:
                raise LegalInputError(f"{role} contains a duplicate JSON key")
            result[key] = value
        return result

    try:
        value = json.loads(
            contents,
            object_pairs_hook=pairs,
            parse_constant=lambda token: (_ for _ in ()).throw(
                LegalInputError(f"{role} contains non-finite JSON: {token}")
            ),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LegalInputError(f"{role} is not strict UTF-8 JSON") from exc
    return mapping(value, role=role)


def mapping(value: object, *, role: str) -> dict[str, object]:
    if type(value) is not dict:
        raise LegalInputError(f"{role} must be a JSON object")
    return value


def sequence(value: object, *, role: str) -> list[object]:
    if type(value) is not list:
        raise LegalInputError(f"{role} must be a JSON array")
    return value


def safe_string(value: object, *, role: str) -> str:
    if (
        type(value) is not str
        or not value
        or len(value) > 2048
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise LegalInputError(f"{role} is not a bounded canonical string")
    return value


def exact_keys(value: Mapping[str, object], expected: set[str], *, role: str) -> None:
    if set(value) != expected:
        raise LegalInputError(f"{role} has unknown or missing fields")


def capture_regular_file(path: Path, *, role: str, maximum: int) -> bytes:
    path = canonical_existing_path(path, role=role)
    descriptor = -1
    try:
        named = os.lstat(path)
        descriptor = os.open(
            path,
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        opened = os.fstat(descriptor)
        _validate_regular(opened, role=role, maximum=maximum)
        if _stable_state(named) != _stable_state(opened):
            raise LegalInputError(f"{role} identity changed during capture")
        contents = _read_descriptor(descriptor, opened, role=role)
        if _stable_state(os.lstat(path)) != _stable_state(opened):
            raise LegalInputError(f"{role} path binding changed during capture")
        return contents
    except LegalInputError:
        raise
    except OSError as exc:
        raise LegalInputError(f"{role} is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def capture_tree(
    root: Path,
    *,
    role: str,
    retain: Callable[[str], bool] | None = None,
    skip_root_node_modules: bool = False,
    budget: CaptureBudget | None = None,
    seen_inodes: set[tuple[int, int]] | None = None,
    maximum_file_bytes: int = MAX_INPUT_FILE_BYTES,
) -> TreeCapture:
    if type(maximum_file_bytes) is not int or not 0 < maximum_file_bytes <= MAX_TREE_BYTES:
        raise LegalInputError(f"{role} file-size budget is invalid")
    root = canonical_existing_path(root, role=role)
    budget = budget or CaptureBudget()
    seen_inodes = seen_inodes if seen_inodes is not None else set()
    descriptor = -1
    try:
        named = os.lstat(root)
        descriptor = os.open(
            root,
            os.O_RDONLY
            | os.O_DIRECTORY
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
        )
        opened = os.fstat(descriptor)
        _validate_directory(opened, role=role, root_device=opened.st_dev)
        if _stable_state(named) != _stable_state(opened):
            raise LegalInputError(f"{role} identity changed during capture")
        records: list[FileRecord] = []
        retained: dict[str, bytes] = {}
        _scan_directory(
            descriptor,
            prefix=PurePosixPath(),
            role=role,
            root_device=opened.st_dev,
            records=records,
            retained=retained,
            retain=retain,
            skip_root_node_modules=skip_root_node_modules,
            budget=budget,
            seen_inodes=seen_inodes,
            depth=0,
            maximum_file_bytes=maximum_file_bytes,
        )
        if _stable_state(os.fstat(descriptor)) != _stable_state(opened):
            raise LegalInputError(f"{role} root changed during capture")
        if _stable_state(os.lstat(root)) != _stable_state(opened):
            raise LegalInputError(f"{role} root binding changed during capture")
    except LegalInputError:
        raise
    except OSError as exc:
        raise LegalInputError(f"{role} is unavailable or changed during capture") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    ordered = tuple(sorted(records, key=lambda item: item.path))
    return TreeCapture(
        files=ordered,
        retained=dict(sorted(retained.items())),
        total_bytes=sum(record.size for record in ordered),
        tree_sha256=record_tree_digest(ordered),
    )


def canonical_existing_path(path: Path, *, role: str) -> Path:
    if not isinstance(path, Path) or not path.is_absolute():
        raise LegalInputError(f"{role} path must be absolute")
    spelling = os.fspath(path)
    if "\x00" in spelling or spelling != os.path.normpath(spelling):
        raise LegalInputError(f"{role} path is ambiguous")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise LegalInputError(f"{role} is unavailable") from exc
    if resolved != path:
        raise LegalInputError(f"{role} path is not canonical")
    return path


def _scan_directory(
    descriptor: int,
    *,
    prefix: PurePosixPath,
    role: str,
    root_device: int,
    records: list[FileRecord],
    retained: dict[str, bytes],
    retain: Callable[[str], bool] | None,
    skip_root_node_modules: bool,
    budget: CaptureBudget,
    seen_inodes: set[tuple[int, int]],
    depth: int,
    maximum_file_bytes: int,
) -> None:
    if depth > MAX_TREE_DEPTH:
        raise LegalInputError(f"{role} exceeds its maximum directory depth")
    initial = os.fstat(descriptor)
    _validate_directory(initial, role=role, root_device=root_device)
    names = tuple(sorted(os.listdir(descriptor)))
    for name in names:
        _safe_component(name, role=role)
        named = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        relative = prefix / name
        relative_text = relative.as_posix()
        if stat.S_ISDIR(named.st_mode):
            child = _open_child_directory(descriptor, name, role=role)
            try:
                opened = os.fstat(child)
                _validate_directory(opened, role=role, root_device=root_device)
                if _stable_state(opened) != _stable_state(named):
                    raise LegalInputError(f"{role} directory changed during capture")
                if skip_root_node_modules and not prefix.parts and name == "node_modules":
                    if _stable_state(os.fstat(child)) != _stable_state(opened):
                        raise LegalInputError(f"{role} nested dependencies changed")
                else:
                    _scan_directory(
                        child,
                        prefix=relative,
                        role=role,
                        root_device=root_device,
                        records=records,
                        retained=retained,
                        retain=retain,
                        skip_root_node_modules=False,
                        budget=budget,
                        seen_inodes=seen_inodes,
                        depth=depth + 1,
                        maximum_file_bytes=maximum_file_bytes,
                    )
                if _stable_state(os.fstat(child)) != _stable_state(opened):
                    raise LegalInputError(f"{role} directory changed during capture")
            finally:
                os.close(child)
            _require_named_state(descriptor, name, opened, role=role)
            continue
        _validate_regular(named, role=role, maximum=maximum_file_bytes)
        inode = (named.st_dev, named.st_ino)
        if inode in seen_inodes:
            raise LegalInputError(f"{role} contains aliased files")
        seen_inodes.add(inode)
        contents = _read_named_regular(
            descriptor, name, named, role=role, maximum=maximum_file_bytes
        )
        budget.charge(len(contents), role=role)
        record = FileRecord(relative_text, len(contents), digest(contents))
        records.append(record)
        if retain is not None and retain(relative_text):
            retained[relative_text] = contents
    if tuple(sorted(os.listdir(descriptor))) != names or _stable_state(os.fstat(descriptor)) != (
        _stable_state(initial)
    ):
        raise LegalInputError(f"{role} directory inventory changed during capture")


def _open_child_directory(parent: int, name: str, *, role: str) -> int:
    try:
        return os.open(
            name,
            os.O_RDONLY
            | os.O_DIRECTORY
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
            dir_fd=parent,
        )
    except OSError as exc:
        raise LegalInputError(f"{role} contains an unsafe directory") from exc


def _read_named_regular(
    parent: int, name: str, named: os.stat_result, *, role: str, maximum: int
) -> bytes:
    descriptor = -1
    try:
        descriptor = os.open(
            name,
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
            dir_fd=parent,
        )
        opened = os.fstat(descriptor)
        _validate_regular(opened, role=role, maximum=maximum)
        if _stable_state(opened) != _stable_state(named):
            raise LegalInputError(f"{role} file identity changed during capture")
        contents = _read_descriptor(descriptor, opened, role=role)
        _require_named_state(parent, name, opened, role=role)
        return contents
    except LegalInputError:
        raise
    except OSError as exc:
        raise LegalInputError(f"{role} file is unavailable or changed") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _read_descriptor(descriptor: int, opened: os.stat_result, *, role: str) -> bytes:
    chunks: list[bytes] = []
    offset = 0
    while offset < opened.st_size:
        chunk = os.pread(descriptor, min(64 * 1024, opened.st_size - offset), offset)
        if not chunk:
            raise LegalInputError(f"{role} file ended during capture")
        chunks.append(chunk)
        offset += len(chunk)
    if os.pread(descriptor, 1, opened.st_size):
        raise LegalInputError(f"{role} file grew during capture")
    if _stable_state(os.fstat(descriptor)) != _stable_state(opened):
        raise LegalInputError(f"{role} file changed during capture")
    return b"".join(chunks)


def _require_named_state(
    parent: int,
    name: str,
    expected: os.stat_result,
    *,
    role: str,
) -> None:
    observed = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if _stable_state(observed) != _stable_state(expected):
        raise LegalInputError(f"{role} entry binding changed during capture")


def _validate_regular(value: os.stat_result, *, role: str, maximum: int) -> None:
    if not stat.S_ISREG(value.st_mode) or value.st_size < 0:
        raise LegalInputError(f"{role} contains a nonregular file")
    if value.st_nlink != 1:
        raise LegalInputError(f"{role} contains an aliased file")
    if value.st_size > maximum:
        raise LegalInputError(
            f"{role} contains an oversized file ({value.st_size} bytes; limit {maximum})"
        )


def _validate_directory(value: os.stat_result, *, role: str, root_device: int) -> None:
    if not stat.S_ISDIR(value.st_mode) or value.st_dev != root_device:
        raise LegalInputError(f"{role} contains a non-directory or foreign entry")


def _safe_component(name: str, *, role: str) -> None:
    try:
        encoded = name.encode("ascii")
    except UnicodeEncodeError as exc:
        raise LegalInputError(f"{role} contains a non-ASCII path") from exc
    if (
        name in {"", ".", ".."}
        or len(encoded) > 255
        or "/" in name
        or "\\" in name
        or any(byte < 0x20 or byte == 0x7F for byte in encoded)
    ):
        raise LegalInputError(f"{role} contains an ambiguous path")


def _stable_state(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_uid,
        value.st_gid,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
        getattr(value, "st_flags", 0),
    )
