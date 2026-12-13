"""Atomic no-replace publication for qualified release directories."""

from __future__ import annotations

import ctypes
import errno
import hashlib
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError


def publish_directory_no_replace(source: Path, destination: Path) -> None:
    """Atomically publish one qualified sibling tree without replacing a target."""

    source, destination = _qualified_sibling_paths(source, destination)
    parent_descriptor = _open_directory(source.parent)
    source_descriptor = -1
    renamed = False
    try:
        parent_binding = _directory_binding(os.fstat(parent_descriptor))
        _validate_parent_binding(source.parent, parent_descriptor, parent_binding)
        source_descriptor = _open_directory_at(
            parent_descriptor,
            source.name,
            label="release stage",
        )
        source_status = os.fstat(source_descriptor)
        _validate_root_status(source_status, parent_device=parent_binding[0])
        bound_root = _tree_record((), "directory", source_status)
        inventory = _flush_and_snapshot_tree(source_descriptor, bound_root)
        _validate_bound_tree_name(
            parent_descriptor,
            source.name,
            bound_root=bound_root,
            inventory=inventory,
            label="release stage",
        )
        _validate_parent_binding(source.parent, parent_descriptor, parent_binding)
        _require_name_absent(parent_descriptor, destination.name, destination)

        _rename_directory_no_replace(
            parent_descriptor,
            source.name,
            destination.name,
            destination,
        )
        renamed = True
        _require_name_absent(parent_descriptor, source.name, source)
        _validate_bound_tree_name(
            parent_descriptor,
            destination.name,
            bound_root=bound_root,
            inventory=inventory,
            label="published release directory",
        )
        _validate_parent_binding(source.parent, parent_descriptor, parent_binding)
        try:
            os.fsync(parent_descriptor)
        except OSError as exc:
            raise ReleaseValidationError(
                "release output was renamed, but parent-directory durability could not be "
                "confirmed; preserve the output and treat it as unqualified"
            ) from exc
        _validate_parent_binding(source.parent, parent_descriptor, parent_binding)
        _require_name_absent(parent_descriptor, source.name, source)
        _validate_bound_tree_name(
            parent_descriptor,
            destination.name,
            bound_root=bound_root,
            inventory=inventory,
            label="published release directory",
        )
    except ReleaseValidationError as exc:
        if renamed:
            raise ReleaseValidationError(
                "release directory was renamed, but final qualification failed; "
                "preserve every output and treat it as unqualified"
            ) from exc
        raise
    finally:
        if source_descriptor >= 0:
            os.close(source_descriptor)
        os.close(parent_descriptor)


_DirectoryBinding = tuple[int, int, int, int, int, int]


@dataclass(frozen=True)
class _TreeRecord:
    relative: tuple[str, ...]
    kind: str
    device: int
    inode: int
    mode: int
    uid: int
    gid: int
    links: int
    size: int
    flags: int
    digest: bytes


def _qualified_sibling_paths(source: Path, destination: Path) -> tuple[Path, Path]:
    source = Path(source)
    destination = Path(destination)
    if not source.is_absolute() or not destination.is_absolute():
        raise ReleaseValidationError("atomic release publication requires absolute paths")
    if source.parent != destination.parent:
        raise ReleaseValidationError("atomic release publication requires sibling paths")
    if ".." in source.parent.parts:
        raise ReleaseValidationError("atomic release publication rejects parent aliases")
    _validate_safe_basename(source.name)
    _validate_safe_basename(destination.name)
    if source.name == destination.name:
        raise ReleaseValidationError("release stage and output must be different directories")
    return source, destination


def _validate_safe_basename(name: str) -> None:
    try:
        encoded = os.fsencode(name)
        name.encode("ascii")
    except (UnicodeError, ValueError) as exc:
        raise ReleaseValidationError(
            "atomic release publication requires safe ASCII basenames"
        ) from exc
    if (
        name in {"", ".", ".."}
        or name != name.strip()
        or b"\0" in encoded
        or os.sep in name
        or (os.altsep is not None and os.altsep in name)
    ):
        raise ReleaseValidationError("atomic release publication requires safe basenames")


def _flush_and_snapshot_tree(
    root_descriptor: int,
    bound_root: _TreeRecord,
) -> tuple[_TreeRecord, ...]:
    first = _snapshot_directory_tree(root_descriptor, flush=True)
    second = _snapshot_directory_tree(root_descriptor, flush=False)
    if first != second or not first or first[0] != bound_root:
        raise ReleaseValidationError("release directory tree changed while it was flushed")
    return first


def _snapshot_directory_tree(
    root_descriptor: int,
    *,
    flush: bool,
) -> tuple[_TreeRecord, ...]:
    root_status = os.fstat(root_descriptor)
    _validate_root_status(root_status, parent_device=root_status.st_dev)
    seen: set[tuple[int, int]] = set()
    return tuple(
        _scan_directory(
            root_descriptor,
            relative=(),
            root_device=root_status.st_dev,
            flush=flush,
            seen=seen,
            is_root=True,
        )
    )


def _scan_directory(
    descriptor: int,
    *,
    relative: tuple[str, ...],
    root_device: int,
    flush: bool,
    seen: set[tuple[int, int]],
    is_root: bool,
) -> list[_TreeRecord]:
    initial = os.fstat(descriptor)
    _validate_directory_status(initial, root_device=root_device, is_root=is_root)
    directory_record = _tree_record(relative, "directory", initial)
    _remember_inode(directory_record, seen)
    names = _directory_names(descriptor)
    records = [directory_record]
    for name in names:
        child_relative = (*relative, name)
        try:
            found = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        except OSError as exc:
            raise ReleaseValidationError(
                "release directory tree changed during inspection"
            ) from exc
        if stat.S_ISREG(found.st_mode):
            record = _inspect_regular_file(
                descriptor,
                name,
                relative=child_relative,
                root_device=root_device,
                flush=flush,
            )
            _remember_inode(record, seen)
            records.append(record)
            _validate_entry_name(descriptor, name, record)
            continue
        if stat.S_ISDIR(found.st_mode):
            child = _open_directory_at(descriptor, name, label="release stage directory")
            try:
                opened = os.fstat(child)
                if _inode(opened) != _inode(found):
                    raise ReleaseValidationError("release directory tree changed during inspection")
                child_records = _scan_directory(
                    child,
                    relative=child_relative,
                    root_device=root_device,
                    flush=flush,
                    seen=seen,
                    is_root=False,
                )
            finally:
                os.close(child)
            records.extend(child_records)
            _validate_entry_name(descriptor, name, child_records[0])
            continue
        raise ReleaseValidationError("release stage contains an unsafe filesystem entry")
    if _directory_names(descriptor) != names:
        raise ReleaseValidationError("release directory inventory changed during inspection")
    if flush:
        try:
            os.fsync(descriptor)
        except OSError as exc:
            raise ReleaseValidationError(
                "release directory durability could not be confirmed"
            ) from exc
    final = os.fstat(descriptor)
    if _tree_record(relative, "directory", final) != directory_record:
        raise ReleaseValidationError("release directory changed during inspection")
    return records


def _inspect_regular_file(
    parent_descriptor: int,
    name: str,
    *,
    relative: tuple[str, ...],
    root_device: int,
    flush: bool,
) -> _TreeRecord:
    descriptor = _open_regular_file_at(parent_descriptor, name, label="release stage file")
    try:
        initial = os.fstat(descriptor)
        _validate_regular_status(initial, root_device=root_device)
        size, digest = _descriptor_content(descriptor, initial)
        if flush:
            try:
                os.fsync(descriptor)
            except OSError as exc:
                raise ReleaseValidationError(
                    "release file durability could not be confirmed"
                ) from exc
        final = os.fstat(descriptor)
        record = _tree_record(relative, "file", final, digest=digest)
        if _stable_file_state(final) != _stable_file_state(initial) or size != final.st_size:
            raise ReleaseValidationError("release file changed while it was inspected")
        return record
    finally:
        os.close(descriptor)


def _validate_root_status(status: os.stat_result, *, parent_device: int) -> None:
    _validate_directory_status(status, root_device=parent_device, is_root=True)
    if status.st_dev != parent_device:
        raise ReleaseValidationError("release stage must not cross a filesystem boundary")


def _validate_directory_status(
    status: os.stat_result,
    *,
    root_device: int,
    is_root: bool,
) -> None:
    mode = stat.S_IMODE(status.st_mode)
    if not stat.S_ISDIR(status.st_mode) or status.st_dev != root_device:
        raise ReleaseValidationError("release stage contains a foreign directory")
    if status.st_uid != os.geteuid():
        raise ReleaseValidationError("release stage entries must be owned by the current user")
    if is_root and mode != 0o700:
        raise ReleaseValidationError(
            "release stage must be owned by the current user with mode 0700"
        )
    if not is_root and (mode & 0o700) != 0o700:
        raise ReleaseValidationError("release stage directories must grant owner-only mutation")
    if _has_unsafe_mode_bits(mode):
        raise ReleaseValidationError("release stage contains an unsafe directory mode")


def _validate_regular_status(status: os.stat_result, *, root_device: int) -> None:
    mode = stat.S_IMODE(status.st_mode)
    if not stat.S_ISREG(status.st_mode) or status.st_dev != root_device:
        raise ReleaseValidationError("release stage contains a foreign regular file")
    if status.st_uid != os.geteuid():
        raise ReleaseValidationError("release stage entries must be owned by the current user")
    if status.st_nlink != 1:
        raise ReleaseValidationError("release stage files must have one filesystem link")
    if (mode & 0o400) == 0 or _has_unsafe_mode_bits(mode):
        raise ReleaseValidationError("release stage contains an unsafe regular-file mode")


def _has_unsafe_mode_bits(mode: int) -> bool:
    return bool(mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX | 0o022))


def _tree_record(
    relative: tuple[str, ...],
    kind: str,
    status: os.stat_result,
    *,
    digest: bytes = b"",
) -> _TreeRecord:
    return _TreeRecord(
        relative=relative,
        kind=kind,
        device=status.st_dev,
        inode=status.st_ino,
        mode=stat.S_IMODE(status.st_mode),
        uid=status.st_uid,
        gid=status.st_gid,
        links=status.st_nlink,
        size=status.st_size if kind == "file" else 0,
        flags=int(getattr(status, "st_flags", 0)),
        digest=digest,
    )


def _remember_inode(record: _TreeRecord, seen: set[tuple[int, int]]) -> None:
    identity = record.device, record.inode
    if identity in seen:
        raise ReleaseValidationError("release stage repeats a filesystem object")
    seen.add(identity)


def _directory_names(descriptor: int) -> tuple[str, ...]:
    try:
        names = os.listdir(descriptor)
    except OSError as exc:
        raise ReleaseValidationError("release directory inventory is unavailable") from exc
    if any(type(name) is not str or name in {"", ".", ".."} for name in names):
        raise ReleaseValidationError("release directory inventory contains an unsafe name")
    return tuple(sorted(names, key=os.fsencode))


def _validate_entry_name(parent_descriptor: int, name: str, record: _TreeRecord) -> None:
    try:
        status = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
    except OSError as exc:
        raise ReleaseValidationError("release directory entry changed during inspection") from exc
    if _tree_record(record.relative, record.kind, status, digest=record.digest) != record:
        raise ReleaseValidationError("release directory entry changed during inspection")


def _directory_binding(status: os.stat_result) -> _DirectoryBinding:
    if not stat.S_ISDIR(status.st_mode):
        raise ReleaseValidationError("release publication parent is not a directory")
    return (
        status.st_dev,
        status.st_ino,
        stat.S_IMODE(status.st_mode),
        status.st_uid,
        status.st_gid,
        int(getattr(status, "st_flags", 0)),
    )


def _validate_parent_binding(
    path: Path,
    descriptor: int,
    expected: _DirectoryBinding,
) -> None:
    if _directory_binding(os.fstat(descriptor)) != expected:
        raise ReleaseValidationError("release publication parent changed")
    current = _open_directory(path)
    try:
        if _directory_binding(os.fstat(current)) != expected:
            raise ReleaseValidationError("release publication parent changed")
    finally:
        os.close(current)


def _validate_bound_tree_name(
    parent_descriptor: int,
    name: str,
    *,
    bound_root: _TreeRecord,
    inventory: tuple[_TreeRecord, ...],
    label: str,
) -> None:
    descriptor = _open_directory_at(parent_descriptor, name, label=label)
    try:
        if _tree_record((), "directory", os.fstat(descriptor)) != bound_root:
            raise ReleaseValidationError(f"{label} changed during publication")
        if _snapshot_directory_tree(descriptor, flush=False) != inventory:
            raise ReleaseValidationError(f"{label} tree changed during publication")
        if _tree_record((), "directory", os.fstat(descriptor)) != bound_root:
            raise ReleaseValidationError(f"{label} changed during publication")
    finally:
        os.close(descriptor)
    try:
        status = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} changed during publication") from exc
    if _tree_record((), "directory", status) != bound_root:
        raise ReleaseValidationError(f"{label} changed during publication")


def _require_name_absent(parent_descriptor: int, name: str, path: Path) -> None:
    try:
        os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ReleaseValidationError("release publication namespace is unavailable") from exc
    raise ReleaseValidationError(f"release output already exists: {path}")


def try_renameat_exclusive(parent: int, source: str, target: str) -> int | None:
    """Rename siblings without replacement. Return None on success or the syscall errno."""
    if sys.platform == "darwin":
        name, flag = "renameatx_np", 0x4  # RENAME_EXCL
    elif sys.platform.startswith("linux"):
        name, flag = "renameat2", 0x1  # RENAME_NOREPLACE
    else:
        raise NotImplementedError
    function = getattr(ctypes.CDLL(None, use_errno=True), name, None)
    if function is None:
        raise NotImplementedError
    function.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    function.restype = ctypes.c_int
    if function(parent, os.fsencode(source), parent, os.fsencode(target), flag) != 0:
        return ctypes.get_errno()
    return None


def _rename_directory_no_replace(
    parent_descriptor: int,
    source_name: str,
    destination_name: str,
    destination: Path,
) -> None:
    try:
        number = try_renameat_exclusive(parent_descriptor, source_name, destination_name)
    except NotImplementedError:
        raise ReleaseValidationError(
            "atomic no-replace release publication is unavailable"
        ) from None
    if number is None:
        return
    if number == errno.EEXIST:
        raise ReleaseValidationError(f"release output already exists: {destination}")
    raise ReleaseValidationError("atomic release publication failed closed") from OSError(
        number, os.strerror(number)
    )


def publish_file_no_replace(source: Path, destination: Path) -> None:
    """Atomically publish one fsynced sibling file without replacing a target."""

    if source.parent != destination.parent:
        raise ReleaseValidationError("atomic release publication requires sibling paths")
    if source.name in {"", ".", ".."} or destination.name in {"", ".", ".."}:
        raise ReleaseValidationError("atomic release publication requires safe basenames")
    if source.name == destination.name:
        raise ReleaseValidationError("release stage and output must be different files")
    parent_descriptor = _open_directory(source.parent)
    source_descriptor = -1
    owned_target: tuple[int, int] | None = None
    try:
        source_descriptor = _open_regular_file_at(
            parent_descriptor,
            source.name,
            label="release stage",
        )
        source_status = os.fstat(source_descriptor)
        bound_mode = stat.S_IMODE(source_status.st_mode)
        bound_uid = source_status.st_uid
        if bound_uid != os.geteuid() or bound_mode != 0o600:
            raise ReleaseValidationError(
                "release stage must be owned by the current user with mode 0600"
            )
        if source_status.st_nlink != 1:
            raise ReleaseValidationError("release stage must have exactly one filesystem link")
        try:
            os.fsync(source_descriptor)
        except OSError as exc:
            raise ReleaseValidationError("release stage durability could not be confirmed") from exc
        bound_size, bound_digest = _descriptor_content(source_descriptor, source_status)
        bound_inode = _inode(source_status)

        try:
            os.link(
                source.name,
                destination.name,
                src_dir_fd=parent_descriptor,
                dst_dir_fd=parent_descriptor,
                follow_symlinks=False,
            )
        except FileExistsError as exc:
            raise ReleaseValidationError(f"release output already exists: {destination}") from exc
        except OSError as exc:
            raise ReleaseValidationError("atomic release file publication failed closed") from exc
        owned_target = bound_inode

        try:
            os.stat(
                destination.name,
                dir_fd=parent_descriptor,
                follow_symlinks=False,
            )
        except OSError as exc:
            raise ReleaseValidationError("published release file could not be inspected") from exc
        _validate_file_at(
            parent_descriptor,
            destination.name,
            expected_inode=bound_inode,
            expected_size=bound_size,
            expected_digest=bound_digest,
            expected_mode=bound_mode,
            expected_uid=bound_uid,
            expected_links=2,
            label="published release file",
        )
        _validate_name_inode(
            parent_descriptor,
            source.name,
            expected_inode=bound_inode,
            expected_mode=bound_mode,
            expected_uid=bound_uid,
            label="release stage",
        )
        try:
            os.unlink(source.name, dir_fd=parent_descriptor)
        except OSError as exc:
            raise ReleaseValidationError("release stage changed before publication") from exc
        _validate_file_at(
            parent_descriptor,
            destination.name,
            expected_inode=bound_inode,
            expected_size=bound_size,
            expected_digest=bound_digest,
            expected_mode=bound_mode,
            expected_uid=bound_uid,
            expected_links=1,
            label="published release file",
        )
        try:
            os.fsync(parent_descriptor)
        except OSError as exc:
            raise ReleaseValidationError(
                "release file publication durability failed closed"
            ) from exc
        _validate_file_at(
            parent_descriptor,
            destination.name,
            expected_inode=bound_inode,
            expected_size=bound_size,
            expected_digest=bound_digest,
            expected_mode=bound_mode,
            expected_uid=bound_uid,
            expected_links=1,
            label="published release file",
        )
        owned_target = None
    except BaseException as exc:
        if owned_target is not None:
            try:
                _rollback_owned_file(
                    parent_descriptor,
                    destination.name,
                    expected_inode=owned_target,
                )
            except ReleaseValidationError:
                raise ReleaseValidationError(
                    "release file publication failed and its owned output could not be rolled back"
                ) from exc
        raise
    finally:
        if source_descriptor >= 0:
            os.close(source_descriptor)
        os.close(parent_descriptor)


def _open_regular_file_at(parent_descriptor: int, name: str, *, label: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=parent_descriptor)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} is unavailable") from exc
    try:
        status = os.fstat(descriptor)
        if not stat.S_ISREG(status.st_mode):
            raise ReleaseValidationError(f"{label} must be a regular file")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _descriptor_content(descriptor: int, initial_status: os.stat_result) -> tuple[int, bytes]:
    digest = hashlib.sha256()
    size = 0
    try:
        os.lseek(descriptor, 0, os.SEEK_SET)
        while chunk := os.read(descriptor, 1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
        os.lseek(descriptor, 0, os.SEEK_SET)
    except OSError as exc:
        raise ReleaseValidationError("release file content could not be read") from exc
    final_status = os.fstat(descriptor)
    if (
        _stable_file_state(final_status) != _stable_file_state(initial_status)
        or size != final_status.st_size
    ):
        raise ReleaseValidationError("release file changed while its content was read")
    return size, digest.digest()


def _validate_file_at(
    parent_descriptor: int,
    name: str,
    *,
    expected_inode: tuple[int, int],
    expected_size: int,
    expected_digest: bytes,
    expected_mode: int,
    expected_uid: int,
    expected_links: int,
    label: str,
) -> None:
    descriptor = _open_regular_file_at(parent_descriptor, name, label=label)
    try:
        initial_status = os.fstat(descriptor)
        size, digest = _descriptor_content(descriptor, initial_status)
        final_status = os.fstat(descriptor)
        if (
            _inode(final_status) != expected_inode
            or final_status.st_nlink != expected_links
            or stat.S_IMODE(final_status.st_mode) != expected_mode
            or final_status.st_uid != expected_uid
            or size != expected_size
            or digest != expected_digest
        ):
            raise ReleaseValidationError(f"{label} changed during publication")
    finally:
        os.close(descriptor)


def _validate_name_inode(
    parent_descriptor: int,
    name: str,
    *,
    expected_inode: tuple[int, int],
    expected_mode: int,
    expected_uid: int,
    label: str,
) -> None:
    try:
        status = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} changed during publication") from exc
    if (
        not stat.S_ISREG(status.st_mode)
        or _inode(status) != expected_inode
        or stat.S_IMODE(status.st_mode) != expected_mode
        or status.st_uid != expected_uid
    ):
        raise ReleaseValidationError(f"{label} changed during publication")


def _rollback_owned_file(
    parent_descriptor: int,
    name: str,
    *,
    expected_inode: tuple[int, int],
) -> None:
    try:
        status = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ReleaseValidationError("owned release output could not be inspected") from exc
    if _inode(status) != expected_inode:
        return
    try:
        os.unlink(name, dir_fd=parent_descriptor)
        os.fsync(parent_descriptor)
    except OSError as exc:
        raise ReleaseValidationError("owned release output rollback failed") from exc


def _inode(status: os.stat_result) -> tuple[int, int]:
    return status.st_dev, status.st_ino


def _stable_file_state(status: os.stat_result) -> tuple[int, int, int, int, int, int, int]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
    )


def _open_directory(path: Path) -> int:
    flags = _directory_open_flags()
    try:
        return os.open(path, flags)
    except OSError as exc:
        raise ReleaseValidationError("release publication parent is unavailable") from exc


def _open_directory_at(parent_descriptor: int, name: str, *, label: str) -> int:
    try:
        descriptor = os.open(
            name,
            _directory_open_flags(),
            dir_fd=parent_descriptor,
        )
    except OSError as exc:
        raise ReleaseValidationError(f"{label} is unavailable") from exc
    try:
        if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise ReleaseValidationError(f"{label} must be a directory")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _directory_open_flags() -> int:
    directory = getattr(os, "O_DIRECTORY", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if directory == 0 or nofollow == 0:
        raise ReleaseValidationError("descriptor-safe directory access is unavailable")
    return os.O_RDONLY | directory | nofollow | getattr(os, "O_CLOEXEC", 0)


def fsync_directory_tree(root: Path) -> None:
    """Durably flush one exact descriptor-bound private directory tree."""
    root = Path(root)
    if not root.is_absolute():
        raise ReleaseValidationError("release stage path must be absolute")
    _validate_safe_basename(root.name)
    parent_descriptor = _open_directory(root.parent)
    root_descriptor = -1
    try:
        parent_binding = _directory_binding(os.fstat(parent_descriptor))
        _validate_parent_binding(root.parent, parent_descriptor, parent_binding)
        root_descriptor = _open_directory_at(parent_descriptor, root.name, label="release stage")
        root_status = os.fstat(root_descriptor)
        _validate_root_status(root_status, parent_device=parent_binding[0])
        bound_root = _tree_record((), "directory", root_status)
        inventory = _flush_and_snapshot_tree(root_descriptor, bound_root)
        _validate_bound_tree_name(
            parent_descriptor,
            root.name,
            bound_root=bound_root,
            inventory=inventory,
            label="release stage",
        )
        _validate_parent_binding(root.parent, parent_descriptor, parent_binding)
        try:
            os.fsync(parent_descriptor)
        except OSError as exc:
            raise ReleaseValidationError(
                "release stage parent durability could not be confirmed"
            ) from exc
        _validate_parent_binding(root.parent, parent_descriptor, parent_binding)
        _validate_bound_tree_name(
            parent_descriptor,
            root.name,
            bound_root=bound_root,
            inventory=inventory,
            label="release stage",
        )
    finally:
        if root_descriptor >= 0:
            os.close(root_descriptor)
        os.close(parent_descriptor)
