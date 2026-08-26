"""Descriptor-anchored custody for release-legal inputs and outputs."""

from __future__ import annotations

import ctypes
import errno
import hashlib
import os
import secrets
import stat
import sys
import unicodedata
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from tools.release_legal.model import CapturedFile, ReleaseLegalError

MAX_INPUT_BYTES = 256 * 1024 * 1024
MAX_TREE_FILES = 16_384
MAX_TREE_BYTES = 512 * 1024 * 1024

_Identity = tuple[int, ...]


@dataclass(slots=True)
class StagedOutput:
    output: Path
    parent: Path
    current_name: str
    payloads: dict[str, bytes]
    files: tuple[PurePosixPath, ...]
    directories: tuple[PurePosixPath, ...]
    parent_descriptor: int
    root_descriptor: int
    root_identity: tuple[int, ...]
    closed: bool = False
    committed: bool = False


def capture_file(path: Path, *, label: str, maximum: int = MAX_INPUT_BYTES) -> CapturedFile:
    """Read one stable, canonical, current-user-owned regular file."""

    absolute, named = _canonical_entry(path, label=label, directory=False)
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(absolute, flags)
        before = os.fstat(descriptor)
        _validate_file(before, label=label)
        contents = _read_descriptor(descriptor, before, label=label, maximum=maximum)
        after = os.fstat(descriptor)
        terminal = absolute.lstat()
    except OSError as exc:
        raise ReleaseLegalError(f"{label} could not be read safely") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    identity = _identity(before)
    if (
        identity != _identity(named)
        or identity != _identity(after)
        or identity != _identity(terminal)
    ):
        raise ReleaseLegalError(f"{label} changed while being read")
    return CapturedFile(
        path=absolute,
        contents=contents,
        sha256=hashlib.sha256(contents).hexdigest(),
        identity=identity,
    )


def capture_exact_directory(
    path: Path,
    *,
    expected_filenames: frozenset[str],
    label: str,
) -> tuple[CapturedFile, ...]:
    """Capture one exact flat private directory with no aliases or extra entries."""

    root, named = _canonical_entry(path, label=label, directory=True, private=True)
    descriptor = _open_directory(root, label=label)
    try:
        before = os.fstat(descriptor)
        names, identities = _flat_inventory(descriptor, label=label)
        if frozenset(names) != expected_filenames:
            raise ReleaseLegalError(f"{label} inventory is not exact")
        captured = tuple(
            _capture_at(descriptor, root, name, identities[name], label=label) for name in names
        )
        terminal_names, terminal_identities = _flat_inventory(descriptor, label=label)
        after = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    if (
        _identity(before) != _identity(named)
        or _identity(before) != _identity(after)
        or terminal_names != names
        or terminal_identities != identities
        or _identity(root.lstat()) != _identity(named)
    ):
        raise ReleaseLegalError(f"{label} changed while being captured")
    return captured


def capture_tree(path: Path, *, label: str) -> tuple[CapturedFile, ...]:
    """Capture an exact private directory tree for an optional frozen corpus."""

    root, named = _canonical_entry(path, label=label, directory=True, private=True)
    descriptor = _open_directory(root, label=label)
    files: list[CapturedFile] = []
    aliases: set[tuple[int, int]] = set()
    aggregate = [0]
    try:
        before = os.fstat(descriptor)
        _walk_tree(
            descriptor,
            root=root,
            relative=PurePosixPath("."),
            files=files,
            aliases=aliases,
            aggregate=aggregate,
            label=label,
        )
        after = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    if _identity(before) != _identity(named) or _identity(after) != _identity(named):
        raise ReleaseLegalError(f"{label} changed while being captured")
    terminal = _tree_snapshot_records(files)
    second = _tree_snapshot_records(_recapture_tree(root, label=label))
    if terminal != second or _identity(root.lstat()) != _identity(named):
        raise ReleaseLegalError(f"{label} changed while being captured")
    return tuple(sorted(files, key=lambda item: item.path.as_posix()))


def stage_output(output: Path, payloads: dict[str, bytes]) -> StagedOutput:
    """Write and verify payloads under a private non-final sibling directory."""

    normalized = _normalized_payloads(payloads)
    absolute = output.expanduser().absolute()
    parent = absolute.parent.resolve(strict=True)
    if (
        absolute.parent.absolute() != parent
        or absolute.name in {"", ".", ".."}
        or absolute.name != unicodedata.normalize("NFC", absolute.name)
        or "/" in absolute.name
        or "\\" in absolute.name
    ):
        raise ReleaseLegalError("release-legal output path is not canonical")
    parent_descriptor = _open_directory(parent, label="release-legal output parent")
    staged: StagedOutput | None = None
    stage_name: str | None = None
    try:
        _require_absent(parent_descriptor, absolute.name)
        stage_name = _create_stage_directory(parent_descriptor)
        root_descriptor = _open_directory_at(
            parent_descriptor,
            stage_name,
            label="release-legal staging directory",
        )
        directories = tuple(
            sorted(
                {
                    ancestor
                    for name in normalized
                    for ancestor in PurePosixPath(name).parents
                    if ancestor != PurePosixPath(".")
                },
                key=lambda item: (len(item.parts), item.as_posix()),
            )
        )
        files = tuple(PurePosixPath(name) for name in sorted(normalized))
        staged = StagedOutput(
            output=absolute,
            parent=parent,
            current_name=stage_name,
            payloads=normalized,
            files=files,
            directories=directories,
            parent_descriptor=parent_descriptor,
            root_descriptor=root_descriptor,
            root_identity=_directory_identity(os.fstat(root_descriptor)),
        )
        for directory in directories:
            _make_output_directory(root_descriptor, directory)
        ordered = [path for path in files if path.as_posix() != "manifest.json"]
        ordered.append(PurePosixPath("manifest.json"))
        for path in ordered:
            _write_output_file(root_descriptor, path, normalized[path.as_posix()])
        os.fsync(root_descriptor)
        _verify_staged_output(staged)
        return staged
    except BaseException:
        if staged is not None:
            _discard_output(staged)
        else:
            if stage_name is not None:
                with suppress(OSError):
                    os.rmdir(stage_name, dir_fd=parent_descriptor)
                    os.fsync(parent_descriptor)
            os.close(parent_descriptor)
        raise


def commit_output(staged: StagedOutput) -> Path:
    """Atomically publish a verified stage with descriptor-relative no-replace rename."""

    _require_open_stage(staged)
    _verify_staged_output(staged)
    _require_absent(staged.parent_descriptor, staged.output.name)
    try:
        _rename_no_replace(
            staged.parent_descriptor,
            staged.current_name,
            staged.output.name,
        )
        staged.current_name = staged.output.name
        os.fsync(staged.parent_descriptor)
        _verify_staged_output(staged)
    except BaseException:
        _synchronize_staged_name(staged)
        if staged.current_name == staged.output.name:
            _hide_failed_final(staged)
        _discard_output(staged)
        raise
    staged.committed = True
    staged.closed = True
    with suppress(OSError):
        os.close(staged.root_descriptor)
    with suppress(OSError):
        os.close(staged.parent_descriptor)
    return staged.output


def discard_output(staged: StagedOutput) -> None:
    """Remove an unpublished stage after any generation or revalidation failure."""

    if not staged.closed:
        _discard_output(staged)


def _normalized_payloads(payloads: dict[str, bytes]) -> dict[str, bytes]:
    if not payloads or "manifest.json" not in payloads:
        raise ReleaseLegalError("release-legal output inventory is incomplete")
    normalized = {_safe_relative(name): contents for name, contents in payloads.items()}
    folded = {unicodedata.normalize("NFC", name).casefold() for name in normalized}
    if len(normalized) != len(payloads) or len(folded) != len(normalized):
        raise ReleaseLegalError("release-legal output paths alias")
    if any(
        type(contents) is not bytes or len(contents) > MAX_INPUT_BYTES
        for contents in normalized.values()
    ):
        raise ReleaseLegalError("release-legal output payload is invalid")
    return normalized


def _require_open_stage(staged: StagedOutput) -> None:
    if type(staged) is not StagedOutput or staged.closed or staged.committed:
        raise ReleaseLegalError("release-legal staging custody is invalid")


def _require_absent(parent: int, name: str) -> None:
    try:
        os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ReleaseLegalError("release-legal output path could not be checked safely") from exc
    raise ReleaseLegalError("release-legal output directory already exists")


def _unused_stage_name(parent: int) -> str:
    for _attempt in range(32):
        name = f".release-legal-stage-{secrets.token_hex(16)}"
        try:
            os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return name
        except OSError as exc:
            raise ReleaseLegalError("release-legal staging path could not be checked") from exc
    raise ReleaseLegalError("release-legal staging name could not be allocated")


def _create_stage_directory(parent: int) -> str:
    for _attempt in range(32):
        name = _unused_stage_name(parent)
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
            return name
        except FileExistsError:
            continue
        except OSError as exc:
            raise ReleaseLegalError("release-legal staging directory could not be created") from exc
    raise ReleaseLegalError("release-legal staging directory could not be allocated")


def _verify_staged_output(staged: StagedOutput) -> None:
    _require_open_stage(staged)
    try:
        named = os.stat(
            staged.current_name,
            dir_fd=staged.parent_descriptor,
            follow_symlinks=False,
        )
    except OSError as exc:
        raise ReleaseLegalError("release-legal staged output identity is unavailable") from exc
    if (
        _directory_identity(named) != staged.root_identity
        or _directory_identity(os.fstat(staged.root_descriptor)) != staged.root_identity
    ):
        raise ReleaseLegalError("release-legal staged output identity changed")
    current_path = staged.parent / staged.current_name
    observed = {
        item.path.relative_to(current_path).as_posix(): item.contents
        for item in capture_tree(current_path, label="release-legal staged output")
    }
    if observed != staged.payloads:
        raise ReleaseLegalError("release-legal staged output verification failed")


def _hide_failed_final(staged: StagedOutput) -> None:
    hidden = _unused_stage_name(staged.parent_descriptor)
    try:
        _rename_no_replace(staged.parent_descriptor, staged.current_name, hidden)
        staged.current_name = hidden
        os.fsync(staged.parent_descriptor)
    except BaseException as exc:
        raise ReleaseLegalError("failed release-legal output could not be withdrawn") from exc


def _synchronize_staged_name(staged: StagedOutput) -> None:
    matches: list[str] = []
    for name in {staged.current_name, staged.output.name}:
        try:
            status = os.stat(name, dir_fd=staged.parent_descriptor, follow_symlinks=False)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ReleaseLegalError("release-legal output location is indeterminate") from exc
        if _directory_identity(status) == staged.root_identity:
            matches.append(name)
    if len(matches) != 1:
        raise ReleaseLegalError("release-legal output location is indeterminate")
    staged.current_name = matches[0]


def _discard_output(staged: StagedOutput) -> None:
    _require_open_stage(staged)
    failure: Exception | None = None
    try:
        for path in staged.files:
            _remove_output_file(staged.root_descriptor, path)
        for directory in reversed(staged.directories):
            _remove_output_directory(staged.root_descriptor, directory)
        os.fsync(staged.root_descriptor)
        named = os.stat(
            staged.current_name,
            dir_fd=staged.parent_descriptor,
            follow_symlinks=False,
        )
        if _directory_identity(named) != staged.root_identity:
            raise ReleaseLegalError("release-legal staging directory changed before cleanup")
    except BaseException as exc:
        failure = exc
    finally:
        os.close(staged.root_descriptor)
    if failure is None:
        try:
            os.rmdir(staged.current_name, dir_fd=staged.parent_descriptor)
            os.fsync(staged.parent_descriptor)
        except OSError as exc:
            failure = exc
    os.close(staged.parent_descriptor)
    staged.closed = True
    if failure is not None:
        raise ReleaseLegalError("release-legal staging directory could not be removed") from failure


def _remove_output_file(root: int, relative: PurePosixPath) -> None:
    parent = os.dup(root)
    try:
        for part in relative.parts[:-1]:
            try:
                child = _open_directory_at(parent, part, label="release-legal staging directory")
            except FileNotFoundError:
                return
            os.close(parent)
            parent = child
        try:
            status = os.stat(relative.name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return
        _validate_file(status, label="release-legal staged output file")
        os.unlink(relative.name, dir_fd=parent)
        os.fsync(parent)
    finally:
        os.close(parent)


def _remove_output_directory(root: int, relative: PurePosixPath) -> None:
    parent = os.dup(root)
    try:
        for part in relative.parts[:-1]:
            try:
                child = _open_directory_at(parent, part, label="release-legal staging directory")
            except FileNotFoundError:
                return
            os.close(parent)
            parent = child
        try:
            os.rmdir(relative.name, dir_fd=parent)
        except FileNotFoundError:
            return
        os.fsync(parent)
    finally:
        os.close(parent)


def _rename_no_replace(parent: int, source: str, target: str) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    encoded_source = os.fsencode(source)
    encoded_target = os.fsencode(target)
    if sys.platform == "darwin":
        rename = libc.renameatx_np
        rename.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        rename.restype = ctypes.c_int
        result = rename(parent, encoded_source, parent, encoded_target, 0x00000004)
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        rename = libc.renameat2
        rename.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        rename.restype = ctypes.c_int
        result = rename(parent, encoded_source, parent, encoded_target, 0x00000001)
    else:
        raise ReleaseLegalError("atomic no-replace directory publication is unsupported")
    if result == 0:
        return
    number = ctypes.get_errno()
    if number in {errno.EEXIST, errno.ENOTEMPTY}:
        raise ReleaseLegalError("release-legal output directory already exists")
    raise ReleaseLegalError("release-legal atomic publication failed") from OSError(
        number, os.strerror(number)
    )


def tree_sha256(files: tuple[CapturedFile, ...]) -> str:
    """Hash a stable path/size/content inventory without path-root leakage."""

    digest = hashlib.sha256()
    for relative, size, sha256 in _tree_digest_records(files):
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(size).encode("ascii"))
        digest.update(b"\0")
        digest.update(sha256.encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def assert_distinct_files(files: tuple[CapturedFile, ...]) -> None:
    """Reject pathname or inode aliases across all explicit file inputs."""

    paths: set[Path] = set()
    identities: set[tuple[int, int]] = set()
    for item in files:
        inode = (item.identity[0], item.identity[1])
        if item.path in paths or inode in identities:
            raise ReleaseLegalError("release-legal input files alias")
        paths.add(item.path)
        identities.add(inode)


def _canonical_entry(
    path: Path,
    *,
    label: str,
    directory: bool,
    private: bool = False,
) -> tuple[Path, os.stat_result]:
    try:
        absolute = path.expanduser().absolute()
        resolved = path.expanduser().resolve(strict=True)
        status = resolved.lstat()
    except OSError as exc:
        raise ReleaseLegalError(f"{label} is unavailable") from exc
    if absolute != resolved:
        raise ReleaseLegalError(f"{label} path must be canonical and must not use symlinks")
    if directory:
        _validate_directory(status, label=label, private=private)
    else:
        _validate_file(status, label=label)
    return resolved, status


def _validate_file(status: os.stat_result, *, label: str) -> None:
    mode = stat.S_IMODE(status.st_mode)
    if (
        not stat.S_ISREG(status.st_mode)
        or stat.S_ISLNK(status.st_mode)
        or status.st_uid != os.geteuid()
        or status.st_nlink != 1
        or mode & 0o022
        or not mode & 0o400
    ):
        raise ReleaseLegalError(f"{label} is not a safe regular file")


def _validate_directory(status: os.stat_result, *, label: str, private: bool) -> None:
    mode = stat.S_IMODE(status.st_mode)
    if (
        not stat.S_ISDIR(status.st_mode)
        or stat.S_ISLNK(status.st_mode)
        or status.st_uid != os.geteuid()
        or mode & 0o022
        or (private and mode != 0o700)
    ):
        raise ReleaseLegalError(f"{label} is not a safe directory")


def _open_directory(path: Path, *, label: str) -> int:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        descriptor = os.open(path, flags)
        _validate_directory(os.fstat(descriptor), label=label, private=False)
    except OSError as exc:
        raise ReleaseLegalError(f"{label} could not be opened safely") from exc
    return descriptor


def _open_directory_at(parent: int, name: str, *, label: str) -> int:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    descriptor = os.open(name, flags, dir_fd=parent)
    _validate_directory(os.fstat(descriptor), label=label, private=True)
    return descriptor


def _read_descriptor(
    descriptor: int,
    status: os.stat_result,
    *,
    label: str,
    maximum: int,
) -> bytes:
    if status.st_size <= 0 or status.st_size > maximum:
        raise ReleaseLegalError(f"{label} size is invalid")
    chunks: list[bytes] = []
    remaining = status.st_size
    while remaining:
        chunk = os.read(descriptor, min(1024 * 1024, remaining))
        if not chunk:
            raise ReleaseLegalError(f"{label} changed while being read")
        chunks.append(chunk)
        remaining -= len(chunk)
    if os.read(descriptor, 1):
        raise ReleaseLegalError(f"{label} changed while being read")
    return b"".join(chunks)


def _flat_inventory(descriptor: int, *, label: str) -> tuple[tuple[str, ...], dict[str, _Identity]]:
    before = os.fstat(descriptor)
    with os.scandir(descriptor) as iterator:
        names = tuple(sorted(entry.name for entry in iterator))
    if _identity(before) != _identity(os.fstat(descriptor)):
        raise ReleaseLegalError(f"{label} changed while being listed")
    _validate_names(names, label=label)
    identities: dict[str, _Identity] = {}
    inodes: set[tuple[int, int]] = set()
    for name in names:
        status = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        _validate_file(status, label=f"{label} entry")
        identity = _identity(status)
        inode = (identity[0], identity[1])
        if inode in inodes:
            raise ReleaseLegalError(f"{label} entries alias")
        inodes.add(inode)
        identities[name] = identity
    return names, identities


def _capture_at(
    descriptor: int,
    root: Path,
    name: str,
    expected: _Identity,
    *,
    label: str,
) -> CapturedFile:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    child = os.open(name, flags, dir_fd=descriptor)
    try:
        before = os.fstat(child)
        _validate_file(before, label=f"{label} entry")
        contents = _read_descriptor(child, before, label=f"{label} entry", maximum=MAX_INPUT_BYTES)
        after = os.fstat(child)
        named = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
    finally:
        os.close(child)
    identity = _identity(before)
    if identity != expected or identity != _identity(after) or identity != _identity(named):
        raise ReleaseLegalError(f"{label} changed while being captured")
    return CapturedFile(
        path=root / name,
        contents=contents,
        sha256=hashlib.sha256(contents).hexdigest(),
        identity=identity,
    )


def _walk_tree(
    descriptor: int,
    *,
    root: Path,
    relative: PurePosixPath,
    files: list[CapturedFile],
    aliases: set[tuple[int, int]],
    aggregate: list[int],
    label: str,
) -> None:
    before = os.fstat(descriptor)
    with os.scandir(descriptor) as iterator:
        names = tuple(sorted(entry.name for entry in iterator))
    _validate_names(names, label=label)
    if _identity(before) != _identity(os.fstat(descriptor)):
        raise ReleaseLegalError(f"{label} changed while being listed")
    for name in names:
        status = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        child_relative = PurePosixPath(name) if relative == PurePosixPath(".") else relative / name
        if stat.S_ISDIR(status.st_mode) and not stat.S_ISLNK(status.st_mode):
            _validate_directory(status, label=f"{label} directory", private=False)
            child = _open_directory_at(descriptor, name, label=f"{label} directory")
            try:
                _walk_tree(
                    child,
                    root=root,
                    relative=child_relative,
                    files=files,
                    aliases=aliases,
                    aggregate=aggregate,
                    label=label,
                )
                if _identity(os.fstat(child)) != _identity(status):
                    raise ReleaseLegalError(f"{label} changed while being captured")
            finally:
                os.close(child)
            continue
        _validate_file(status, label=f"{label} file")
        inode = (status.st_dev, status.st_ino)
        if inode in aliases:
            raise ReleaseLegalError(f"{label} files alias")
        aliases.add(inode)
        captured = _capture_at(descriptor, root, name, _identity(status), label=label)
        files.append(
            CapturedFile(
                path=root / child_relative,
                contents=captured.contents,
                sha256=captured.sha256,
                identity=captured.identity,
            )
        )
        aggregate[0] += len(captured.contents)
        if len(files) > MAX_TREE_FILES or aggregate[0] > MAX_TREE_BYTES:
            raise ReleaseLegalError(f"{label} exceeds its resource bounds")


def _recapture_tree(root: Path, *, label: str) -> tuple[CapturedFile, ...]:
    descriptor = _open_directory(root, label=label)
    files: list[CapturedFile] = []
    try:
        _walk_tree(
            descriptor,
            root=root,
            relative=PurePosixPath("."),
            files=files,
            aliases=set(),
            aggregate=[0],
            label=label,
        )
    finally:
        os.close(descriptor)
    return tuple(files)


def _validate_names(names: tuple[str, ...], *, label: str) -> None:
    folded: set[str] = set()
    for name in names:
        key = unicodedata.normalize("NFC", name).casefold()
        if (
            not name
            or name in {".", ".."}
            or "/" in name
            or "\\" in name
            or name != unicodedata.normalize("NFC", name)
            or key in folded
        ):
            raise ReleaseLegalError(f"{label} contains an unsafe or aliased name")
        folded.add(key)


def _safe_relative(value: str) -> str:
    if type(value) is not str or not value or value != unicodedata.normalize("NFC", value):
        raise ReleaseLegalError("release-legal output path is invalid")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts) or "\\" in value:
        raise ReleaseLegalError("release-legal output path is unsafe")
    return path.as_posix()


def _make_output_directory(root: int, relative: PurePosixPath) -> None:
    parent = os.dup(root)
    try:
        for part in relative.parts:
            with suppress(FileExistsError):
                os.mkdir(part, 0o700, dir_fd=parent)
            child = _open_directory_at(parent, part, label="release-legal output directory")
            os.close(parent)
            parent = child
    finally:
        os.close(parent)


def _write_output_file(root: int, relative: PurePosixPath, contents: bytes) -> None:
    parent = os.dup(root)
    try:
        for part in relative.parts[:-1]:
            child = _open_directory_at(parent, part, label="release-legal output directory")
            os.close(parent)
            parent = child
        descriptor = os.open(
            relative.name,
            os.O_RDWR
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=parent,
        )
        try:
            _write_all(descriptor, contents)
            os.fchmod(descriptor, 0o600)
            os.fsync(descriptor)
            status = os.fstat(descriptor)
            os.lseek(descriptor, 0, os.SEEK_SET)
            found = _read_descriptor(
                descriptor,
                status,
                label="release-legal output file",
                maximum=MAX_INPUT_BYTES,
            )
            named = os.stat(relative.name, dir_fd=parent, follow_symlinks=False)
            if found != contents or _identity(status) != _identity(named):
                raise ReleaseLegalError("release-legal output file verification failed")
        finally:
            os.close(descriptor)
        os.fsync(parent)
    finally:
        os.close(parent)


def _write_all(descriptor: int, contents: bytes) -> None:
    view = memoryview(contents)
    offset = 0
    while offset < len(view):
        written = os.write(descriptor, view[offset:])
        if written <= 0:
            raise ReleaseLegalError("release-legal output write made no progress")
        offset += written


def _identity(status: os.stat_result) -> _Identity:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_gid,
        status.st_nlink,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
    )


def _directory_identity(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_gid,
    )


def _tree_digest_records(
    files: tuple[CapturedFile, ...] | list[CapturedFile],
) -> tuple[tuple[str, int, str], ...]:
    if not files:
        return ()
    root = Path(os.path.commonpath([item.path.parent for item in files]))
    return tuple(
        sorted(
            (
                item.path.relative_to(root).as_posix(),
                len(item.contents),
                item.sha256,
            )
            for item in files
        )
    )


def _tree_snapshot_records(
    files: tuple[CapturedFile, ...] | list[CapturedFile],
) -> tuple[tuple[str, _Identity, str], ...]:
    if not files:
        return ()
    root = Path(os.path.commonpath([item.path.parent for item in files]))
    return tuple(
        sorted(
            (
                item.path.relative_to(root).as_posix(),
                item.identity,
                item.sha256,
            )
            for item in files
        )
    )


__all__ = (
    "assert_distinct_files",
    "capture_exact_directory",
    "capture_file",
    "capture_tree",
    "commit_output",
    "discard_output",
    "stage_output",
    "tree_sha256",
)
