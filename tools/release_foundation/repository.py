"""Descriptor-anchored exact worktree verification against one Git commit tree."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_bytes
from tools.release_foundation.trusted_tools import (
    trusted_git_environment,
    trusted_git_executable,
)

_COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}")
_MAX_FILES = 16_384
MAX_PINNED_FILE_BYTES = 16 * 1024 * 1024
_MAX_FILE_BYTES = 32 * 1024 * 1024
# The current source tree is about 86 MiB. Keep a finite aggregate bound while
# accommodating its tests and documentation, without relaxing per-file custody.
_MAX_AGGREGATE_BYTES = 128 * 1024 * 1024
MAX_GIT_METADATA_BYTES = 64 * 1024 * 1024
_MAX_DEPTH = 64


@dataclass(frozen=True, slots=True)
class _TreeFile:
    object_id: str
    executable: bool
    size: int
    sha256: bytes


@dataclass(frozen=True, slots=True)
class _IndexSnapshot:
    flags: bytes
    stage: bytes


@dataclass(frozen=True, slots=True)
class GitObjectAuthoritySnapshot:
    """Stable local Git metadata custody surrounding one object read."""

    identities: tuple[tuple[str, tuple[int, ...] | None], ...]


@dataclass(slots=True)
class _ScanState:
    files: set[str]
    directories: set[str]
    root_device: int
    aggregate_bytes: int = 0


def verify_exact_pinned_worktree(
    repository: Path,
    expected_commit: str,
    label: str,
) -> Path:
    """Prove exact HEAD/index/worktree bytes, modes, ownership, and inventory."""
    root, _ = verify_and_capture_worktree(repository, expected_commit, label)
    return root


type GitFiles = dict[PurePosixPath, tuple[bytes, bool]]


def verify_and_capture_worktree(
    repository: Path,
    expected_commit: str,
    label: str,
    *,
    include: Callable[[str], bool] | None = None,
    listing_limit: int = MAX_PINNED_FILE_BYTES,
) -> tuple[Path, GitFiles]:
    """Verify every file. Retain bytes and modes only for explicitly selected paths."""
    if type(expected_commit) is not str or _COMMIT_PATTERN.fullmatch(expected_commit) is None:
        raise ReleaseValidationError(f"{label} commit is invalid")
    root, named_before_git = _canonical_repository_root(repository, label=label)
    if _git_text(root, "rev-parse", "--verify", "HEAD^{commit}") != expected_commit:
        raise ReleaseValidationError(f"{label} checkout is not at its exact pin")
    if _git_text(root, "rev-parse", "--show-object-format") != "sha1":
        raise ReleaseValidationError(f"{label} Git object format is unsupported")
    expected, files = _commit_tree(
        root,
        expected_commit=expected_commit,
        label=label,
        include=include,
        listing_limit=listing_limit if include is not None else MAX_GIT_METADATA_BYTES,
    )
    index_before = _validate_index(root, expected=expected, label=label)
    root_descriptor = _open_directory(root, label=label)
    try:
        initial_root = os.fstat(root_descriptor)
        _validate_directory_status(
            initial_root,
            root_device=initial_root.st_dev,
            label=f"{label} repository root",
        )
        if _stable_identity(initial_root) != _stable_identity(named_before_git):
            raise ReleaseValidationError(f"{label} repository root changed before verification")
        _validate_git_metadata_directory(
            root_descriptor,
            root_device=initial_root.st_dev,
            label=label,
        )
        state = _ScanState(
            files=set(),
            directories=set(),
            root_device=initial_root.st_dev,
        )
        _scan_directory(
            root_descriptor,
            relative=PurePosixPath("."),
            expected=expected,
            state=state,
            label=label,
        )
        final_root = os.fstat(root_descriptor)
        named_root = root.lstat()
        if _stable_identity(initial_root) != _stable_identity(final_root) or _stable_identity(
            final_root
        ) != _stable_identity(named_root):
            raise ReleaseValidationError(f"{label} repository root changed during verification")
    finally:
        os.close(root_descriptor)
    expected_directories = {
        parent.as_posix()
        for relative in expected
        for parent in PurePosixPath(relative).parents
        if parent != PurePosixPath(".")
    }
    if state.files != set(expected) or state.directories != expected_directories:
        raise ReleaseValidationError(f"{label} worktree inventory differs from its pin")
    if _validate_index(root, expected=expected, label=label) != index_before:
        raise ReleaseValidationError(f"{label} Git index changed during verification")
    if _git_text(root, "rev-parse", "--verify", "HEAD^{commit}") != expected_commit:
        raise ReleaseValidationError(f"{label} HEAD changed during verification")
    if _stable_identity(root.lstat()) != _stable_identity(named_before_git):
        raise ReleaseValidationError(f"{label} repository root changed during Git verification")
    return root, files


def _canonical_repository_root(
    repository: Path,
    *,
    label: str,
) -> tuple[Path, os.stat_result]:
    expanded = repository.expanduser()
    try:
        absolute = expanded.absolute()
        root = expanded.resolve(strict=True)
        before = root.lstat()
    except OSError as exc:
        raise ReleaseValidationError(f"{label} repository is unavailable") from exc
    if absolute != root:
        raise ReleaseValidationError(f"{label} repository path must be canonical")
    _validate_directory_status(before, root_device=before.st_dev, label=f"{label} repository root")
    try:
        reported = Path(_git_text(root, "rev-parse", "--show-toplevel")).resolve(strict=True)
        after = root.lstat()
    except OSError as exc:
        raise ReleaseValidationError(f"{label} repository is unavailable") from exc
    if reported != root or _stable_identity(before) != _stable_identity(after):
        raise ReleaseValidationError(f"{label} path is not its stable canonical Git root")
    return root, after


def _commit_tree(
    root: Path,
    *,
    expected_commit: str,
    label: str,
    include: Callable[[str], bool] | None,
    listing_limit: int,
) -> tuple[dict[str, _TreeFile], GitFiles]:
    records = tuple(
        record
        for record in _git_bytes(
            root,
            "ls-tree",
            "-r",
            "-z",
            "--full-tree",
            expected_commit,
            max_stdout=listing_limit,
        ).split(b"\0")
        if record
    )
    if not records or len(records) > _MAX_FILES:
        raise ReleaseValidationError(f"{label} pinned tree inventory is invalid")
    coordinates: dict[str, tuple[str, bool]] = {}
    selected: dict[str, list[str]] = {}
    collision_keys: set[str] = set()
    for record in records:
        try:
            metadata, encoded_path = record.split(b"\t", 1)
            mode, kind, object_id = metadata.split(b" ", 2)
            relative = encoded_path.decode("utf-8")
            object_text = object_id.decode("ascii")
        except (UnicodeError, ValueError) as exc:
            raise ReleaseValidationError(f"{label} pinned tree metadata is invalid") from exc
        safe = _safe_relative(relative, label=label)
        collision_key = unicodedata.normalize("NFC", safe).casefold()
        if (
            kind != b"blob"
            or mode not in {b"100644", b"100755"}
            or _COMMIT_PATTERN.fullmatch(object_text) is None
            or safe in coordinates
            or collision_key in collision_keys
        ):
            raise ReleaseValidationError(f"{label} pinned tree entry is unsupported")
        coordinates[safe] = (object_text, mode == b"100755")
        collision_keys.add(collision_key)
        if include is not None and include(safe):
            selected.setdefault(object_text, []).append(safe)
    blobs = {}
    files = {}
    for oid, data in _read_blobs(root, {oid for oid, _ in coordinates.values()}):
        blobs[oid] = (len(data), hashlib.sha256(data).digest())
        for name in selected.get(oid, ()):
            files[PurePosixPath(name)] = data, coordinates[name][1]
    expected = {
        relative: _TreeFile(object_id, executable, *blobs[object_id])
        for relative, (object_id, executable) in coordinates.items()
    }
    return expected, files


def _read_blobs(root: Path, object_ids: set[str]) -> Iterator[tuple[str, bytes]]:
    ordered = tuple(sorted(object_ids))
    request = b"".join(object_id.encode("ascii") + b"\n" for object_id in ordered)
    checked = _git_bytes(
        root,
        "cat-file",
        "--batch-check=%(objectname) %(objecttype) %(objectsize)",
        input_bytes=request,
    )
    sizes: dict[str, int] = {}
    aggregate = 0
    lines = checked.splitlines()
    if len(lines) != len(ordered):
        raise ReleaseValidationError("trusted Git returned an incomplete blob inventory")
    for expected_id, line in zip(ordered, lines, strict=True):
        try:
            found_id, kind, encoded_size = line.decode("ascii").split(" ")
            size = int(encoded_size)
        except (UnicodeError, ValueError) as exc:
            raise ReleaseValidationError("trusted Git returned invalid blob metadata") from exc
        if found_id != expected_id or kind != "blob" or not 0 <= size <= _MAX_FILE_BYTES:
            raise ReleaseValidationError("trusted Git returned an unsupported blob")
        aggregate += size
        if aggregate > _MAX_AGGREGATE_BYTES:
            raise ReleaseValidationError("pinned Git blobs exceed the aggregate size limit")
        sizes[expected_id] = size
    # Keep each captured child output below the process layer's 64 MiB ceiling,
    # even when the repository's aggregate source inventory is larger.
    batch: list[str] = []
    batch_bytes = 0
    for object_id in ordered:
        if batch and batch_bytes + sizes[object_id] > _MAX_FILE_BYTES:
            yield from _read_blob_batch(root, tuple(batch), sizes)
            batch = []
            batch_bytes = 0
        batch.append(object_id)
        batch_bytes += sizes[object_id]
    if batch:
        yield from _read_blob_batch(root, tuple(batch), sizes)


def _read_blob_batch(
    root: Path, ordered: tuple[str, ...], sizes: dict[str, int]
) -> Iterator[tuple[str, bytes]]:
    payload = _git_bytes(
        root,
        "cat-file",
        "--batch",
        input_bytes=b"".join(object_id.encode("ascii") + b"\n" for object_id in ordered),
        max_stdout=sum(sizes[object_id] for object_id in ordered) + len(ordered) * 96,
    )
    cursor = 0
    for expected_id in ordered:
        boundary = payload.find(b"\n", cursor, cursor + 128)
        if boundary < 0:
            raise ReleaseValidationError("trusted Git returned malformed blob framing")
        try:
            found_id, kind, encoded_size = payload[cursor:boundary].decode("ascii").split(" ")
            size = int(encoded_size)
        except (UnicodeError, ValueError) as exc:
            raise ReleaseValidationError("trusted Git returned malformed blob framing") from exc
        start = boundary + 1
        end = start + size
        if (
            found_id != expected_id
            or kind != "blob"
            or size != sizes[expected_id]
            or end >= len(payload)
            or payload[end : end + 1] != b"\n"
        ):
            raise ReleaseValidationError("trusted Git returned mismatched blob content")
        yield expected_id, payload[start:end]
        cursor = end + 1
    if cursor != len(payload):
        raise ReleaseValidationError("trusted Git returned trailing blob content")


def _validate_index(
    root: Path,
    *,
    expected: dict[str, _TreeFile],
    label: str,
) -> _IndexSnapshot:
    flags = _git_bytes(root, "ls-files", "-v", "-z")
    flagged_paths: set[str] = set()
    for record in (item for item in flags.split(b"\0") if item):
        if not record.startswith(b"H "):
            raise ReleaseValidationError(f"{label} Git index flags are not canonical")
        try:
            path = record[2:].decode("utf-8")
        except UnicodeError as exc:
            raise ReleaseValidationError(f"{label} Git index path is invalid") from exc
        safe = _safe_relative(path, label=label)
        if safe in flagged_paths:
            raise ReleaseValidationError(f"{label} Git index contains duplicate paths")
        flagged_paths.add(safe)
    stage = _git_bytes(root, "ls-files", "--stage", "-z")
    staged: dict[str, tuple[str, str]] = {}
    for record in (item for item in stage.split(b"\0") if item):
        try:
            metadata, encoded_path = record.split(b"\t", 1)
            mode, object_id, stage_number = metadata.decode("ascii").split(" ")
            path = encoded_path.decode("utf-8")
        except (UnicodeError, ValueError) as exc:
            raise ReleaseValidationError(f"{label} Git index metadata is invalid") from exc
        safe = _safe_relative(path, label=label)
        if (
            stage_number != "0"
            or mode not in {"100644", "100755"}
            or _COMMIT_PATTERN.fullmatch(object_id) is None
            or safe in staged
        ):
            raise ReleaseValidationError(f"{label} Git index metadata is non-canonical")
        staged[safe] = (mode, object_id)
    wanted = {
        path: ("100755" if record.executable else "100644", record.object_id)
        for path, record in expected.items()
    }
    if flagged_paths != set(expected) or staged != wanted:
        raise ReleaseValidationError(f"{label} Git index differs from its exact pin")
    return _IndexSnapshot(flags=flags, stage=stage)


def _scan_directory(
    descriptor: int,
    *,
    relative: PurePosixPath,
    expected: dict[str, _TreeFile],
    state: _ScanState,
    label: str,
) -> None:
    if len(relative.parts) > _MAX_DEPTH:
        raise ReleaseValidationError(f"{label} worktree exceeds the depth limit")
    names = _directory_names(descriptor, label=label)
    for name in names:
        if relative == PurePosixPath(".") and name == ".git":
            continue
        child = PurePosixPath(name) if relative == PurePosixPath(".") else relative / name
        child_text = _safe_relative(child.as_posix(), label=label)
        try:
            named = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        except OSError as exc:
            raise ReleaseValidationError(f"{label} worktree entry is unavailable") from exc
        if stat.S_ISDIR(named.st_mode):
            _validate_directory_status(
                named,
                root_device=state.root_device,
                label=f"{label} worktree directory",
            )
            state.directories.add(child_text)
            child_descriptor = _open_child_directory(descriptor, name, label=label)
            try:
                opened = os.fstat(child_descriptor)
                if _stable_identity(opened) != _stable_identity(named):
                    raise ReleaseValidationError(f"{label} worktree directory changed")
                _scan_directory(
                    child_descriptor,
                    relative=child,
                    expected=expected,
                    state=state,
                    label=label,
                )
                final = os.fstat(child_descriptor)
                current = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                if _stable_identity(final) != _stable_identity(opened) or _stable_identity(
                    current
                ) != _stable_identity(opened):
                    raise ReleaseValidationError(f"{label} worktree directory changed")
            finally:
                os.close(child_descriptor)
            continue
        if not stat.S_ISREG(named.st_mode) or named.st_nlink != 1:
            raise ReleaseValidationError(f"{label} worktree contains a non-private file entry")
        record = expected.get(child_text)
        if record is None:
            raise ReleaseValidationError(f"{label} worktree contains undeclared material")
        _verify_file(
            descriptor,
            name,
            named=named,
            record=record,
            state=state,
            label=label,
        )
        state.files.add(child_text)
    if _directory_names(descriptor, label=label) != names:
        raise ReleaseValidationError(f"{label} worktree inventory changed during verification")


def _verify_file(
    parent_descriptor: int,
    name: str,
    *,
    named: os.stat_result,
    record: _TreeFile,
    state: _ScanState,
    label: str,
) -> None:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=parent_descriptor)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} worktree file is unavailable") from exc
    try:
        opened = os.fstat(descriptor)
        expected_mode = 0o755 if record.executable else 0o644
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_dev != state.root_device
            or opened.st_uid != os.geteuid()
            or opened.st_nlink != 1
            or _stable_identity(opened) != _stable_identity(named)
            or stat.S_IMODE(opened.st_mode) != expected_mode
            or getattr(opened, "st_flags", 0) != 0
            or opened.st_size != record.size
        ):
            raise ReleaseValidationError(f"{label} worktree file mode or identity drifted")
        state.aggregate_bytes += opened.st_size
        if state.aggregate_bytes > _MAX_AGGREGATE_BYTES:
            raise ReleaseValidationError(f"{label} worktree exceeds the aggregate size limit")
        sha1 = hashlib.sha1(usedforsecurity=False)
        sha1.update(f"blob {opened.st_size}\0".encode("ascii"))
        sha256 = hashlib.sha256()
        size = 0
        while chunk := os.read(descriptor, 1024 * 1024):
            sha1.update(chunk)
            sha256.update(chunk)
            size += len(chunk)
        final = os.fstat(descriptor)
        current = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        if (
            size != opened.st_size
            or _stable_identity(final) != _stable_identity(opened)
            or _stable_identity(current) != _stable_identity(opened)
            or sha1.hexdigest() != record.object_id
            or sha256.digest() != record.sha256
        ):
            raise ReleaseValidationError(f"{label} worktree bytes changed or differ from its pin")
    finally:
        os.close(descriptor)


def _validate_git_metadata_directory(
    root_descriptor: int,
    *,
    root_device: int,
    label: str,
) -> None:
    try:
        metadata = os.stat(".git", dir_fd=root_descriptor, follow_symlinks=False)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} Git metadata directory is unavailable") from exc
    _validate_directory_status(
        metadata,
        root_device=root_device,
        label=f"{label} Git metadata directory",
    )


def _validate_directory_status(
    status: os.stat_result,
    *,
    root_device: int,
    label: str,
) -> None:
    mode = stat.S_IMODE(status.st_mode)
    if (
        not stat.S_ISDIR(status.st_mode)
        or status.st_dev != root_device
        or status.st_uid != os.geteuid()
        or mode & 0o7022
        or mode & 0o700 != 0o700
        or getattr(status, "st_flags", 0) != 0
    ):
        raise ReleaseValidationError(f"{label} has an unsafe filesystem identity")


def _directory_names(descriptor: int, *, label: str) -> tuple[str, ...]:
    try:
        return tuple(sorted(os.listdir(descriptor)))
    except OSError as exc:
        raise ReleaseValidationError(f"{label} worktree inventory is unavailable") from exc


def _open_directory(path: Path, *, label: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(path, flags)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} repository root is unavailable") from exc


def _open_child_directory(parent: int, name: str, *, label: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(name, flags, dir_fd=parent)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} worktree directory is unavailable") from exc


def _git_text(repository: Path, *arguments: str) -> str:
    try:
        return _git_bytes(repository, *arguments).decode("utf-8").strip()
    except UnicodeError as exc:
        raise ReleaseValidationError("trusted Git returned non-UTF-8 metadata") from exc


def _git_bytes(
    repository: Path,
    *arguments: str,
    input_bytes: bytes | None = None,
    max_stdout: int = MAX_GIT_METADATA_BYTES,
) -> bytes:
    authority = git_object_authority_snapshot(repository)
    output = run_captured_process_bytes(
        (
            trusted_git_executable(),
            "-C",
            str(repository),
            "--literal-pathspecs",
            *arguments,
        ),
        cwd=repository,
        environment=trusted_git_environment(),
        timeout_seconds=60,
        label="trusted Git inspection",
        maximum_bytes=max_stdout,
        input_bytes=input_bytes,
    )
    require_git_object_authority_current(repository, authority)
    return output


def git_object_authority_snapshot(repository: Path) -> GitObjectAuthoritySnapshot:
    """Capture closed local Git object authority and reject redirect metadata."""

    required_directories = (
        (repository, "repository root"),
        (repository / ".git", "Git metadata directory"),
        (repository / ".git/objects", "Git object directory"),
        (repository / ".git/objects/info", "Git object-info directory"),
        (repository / ".git/info", "Git info directory"),
        (repository / ".git/refs", "Git refs directory"),
    )
    identities: list[tuple[str, tuple[int, ...] | None]] = []
    root_device: int | None = None
    for path, label in required_directories:
        try:
            status = path.lstat()
        except OSError as exc:
            raise ReleaseValidationError(f"{label} is unavailable") from exc
        if root_device is None:
            root_device = status.st_dev
        _validate_directory_status(status, root_device=root_device, label=label)
        identities.append((path.relative_to(repository).as_posix(), _stable_identity(status)))

    forbidden = (
        (repository / ".git/commondir", "common-directory"),
        (repository / ".git/objects/info/alternates", "alternate-object"),
        (repository / ".git/info/grafts", "graft"),
        (repository / ".git/refs/replace", "replacement-ref"),
    )
    for path, label in forbidden:
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ReleaseValidationError(f"Git {label} authority is unavailable") from exc
        raise ReleaseValidationError(f"Git {label} authority is forbidden for release pins")

    packed_refs = repository / ".git/packed-refs"
    try:
        packed_status = packed_refs.lstat()
    except FileNotFoundError:
        packed_identity = None
    except OSError as exc:
        raise ReleaseValidationError("Git packed-ref authority is unavailable") from exc
    else:
        if (
            not stat.S_ISREG(packed_status.st_mode)
            or packed_status.st_dev != root_device
            or packed_status.st_uid != os.geteuid()
            or packed_status.st_nlink != 1
            or stat.S_IMODE(packed_status.st_mode) & 0o7022
            or getattr(packed_status, "st_flags", 0) != 0
        ):
            raise ReleaseValidationError("Git packed-ref authority has an unsafe identity")
        packed_identity = _stable_identity(packed_status)
    identities.append((".git/packed-refs", packed_identity))
    return GitObjectAuthoritySnapshot(tuple(identities))


def require_git_object_authority_current(
    repository: Path,
    expected: GitObjectAuthoritySnapshot,
) -> None:
    """Require unchanged local Git object authority after one object read."""

    if git_object_authority_snapshot(repository) != expected:
        raise ReleaseValidationError("Git object authority changed during inspection")


def _safe_relative(value: str, *, label: str) -> str:
    path = PurePosixPath(value)
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise ReleaseValidationError(f"{label} Git path is not UTF-8") from exc
    if (
        not value
        or value != value.strip()
        or path.is_absolute()
        or value != path.as_posix()
        or "\\" in value
        or "\0" in value
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise ReleaseValidationError(f"{label} Git path is unsafe")
    return value


def _stable_identity(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_nlink,
        status.st_uid,
        status.st_gid,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
        getattr(status, "st_flags", 0),
    )
