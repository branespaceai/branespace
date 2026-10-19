from __future__ import annotations

import errno
import os
import secrets
import stat
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    StoredObject,
)

_PRIVATE_DIRECTORY_MODE = 0o700
_PRIVATE_FILE_MODE = 0o600
_TEMPORARY_NAME_ATTEMPTS = 128


@dataclass(frozen=True, slots=True)
class _ObjectParentCustody:
    root: Path
    digest_prefix: str
    root_descriptor: int
    sha256_descriptor: int
    prefix_descriptor: int


@dataclass(frozen=True, slots=True)
class _TemporaryObjectFile:
    name: str
    identity: tuple[int, int]


class LocalObjectStore:
    def __init__(self, *, root: Path) -> None:
        selected = Path(root).expanduser()
        self._root = selected if selected.is_absolute() else selected.absolute()
        self._windows_store = None
        if os.name == "nt":
            from ..windows.store import WindowsLocalObjectStore

            self._windows_store = WindowsLocalObjectStore(root=self._root)

    def put(self, content: bytes) -> StoredObject:
        if self._windows_store is not None:
            return self._windows_store.put(content)
        object_id = ObjectId.from_bytes(content)
        digest = object_id.value
        with _open_object_parent(
            self._root,
            digest[:2],
            create=True,
        ) as custody:
            parent_descriptor = custody.prefix_descriptor
            existing_descriptor = _try_open_regular_file_at(parent_descriptor, digest)
            if existing_descriptor is not None:
                try:
                    existing_content = _read_all(existing_descriptor)
                    if existing_content != content:
                        raise ObjectStoreIntegrityError(f"stored object is corrupt: {object_id}.")
                    # A prior call may have published the name and then failed its
                    # directory fsync. Re-acknowledge both data and the directory
                    # entry before a duplicate put is allowed to report success.
                    os.fsync(existing_descriptor)
                    _validate_object_file_custody(
                        custody,
                        digest,
                        existing_descriptor,
                    )
                    _fsync_directory_descriptor(parent_descriptor)
                    _validate_object_file_custody(
                        custody,
                        digest,
                        existing_descriptor,
                    )
                    return StoredObject(object_id=object_id, size_bytes=len(content))
                finally:
                    os.close(existing_descriptor)

            temporary = _write_temporary_file_at(parent_descriptor, content)
            try:
                os.replace(
                    temporary.name,
                    digest,
                    src_dir_fd=parent_descriptor,
                    dst_dir_fd=parent_descriptor,
                )
                _fsync_directory_descriptor(parent_descriptor)
            except BaseException:
                with suppress(OSError):
                    os.unlink(temporary.name, dir_fd=parent_descriptor)
                raise
            try:
                _validate_published_object_custody(
                    custody,
                    digest,
                    temporary.identity,
                )
            except ObjectStoreIntegrityError:
                _rollback_detached_publication(
                    parent_descriptor,
                    digest,
                    temporary.identity,
                )
                raise

        return StoredObject(object_id=object_id, size_bytes=len(content))

    def export_to(self, object_id: ObjectId, destination) -> StoredObject:
        """Stream one verified object into a backup member."""
        if self._windows_store is not None:
            return self._windows_store.export_to(object_id, destination)
        from .transfer import export_object

        return export_object(self, object_id, destination)

    def import_from(self, object_id: ObjectId, source, *, size_bytes: int) -> StoredObject:
        """Restore one verified backup member without overwriting existing content."""
        if self._windows_store is not None:
            return self._windows_store.import_from(object_id, source, size_bytes=size_bytes)
        from .transfer import import_object

        return import_object(self, object_id, source, size_bytes=size_bytes)

    def get(self, object_id: ObjectId) -> bytes:
        if self._windows_store is not None:
            return self._windows_store.get(object_id)
        with _open_object_parent_for_read(self._root, object_id) as custody:
            parent_descriptor = custody.prefix_descriptor
            descriptor = _open_object_file_at(parent_descriptor, object_id)
            try:
                content = _read_all(descriptor)
                _validate_object_file_custody(
                    custody,
                    object_id.value,
                    descriptor,
                )
            finally:
                os.close(descriptor)
        if ObjectId.from_bytes(content) != object_id:
            raise ObjectStoreIntegrityError(f"stored object is corrupt: {object_id}.")
        return content

    def get_bounded(self, object_id: ObjectId, *, max_bytes: int) -> bytes | None:
        if self._windows_store is not None:
            return self._windows_store.get_bounded(object_id, max_bytes=max_bytes)
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int):
            raise ValueError("max_bytes must be an integer.")
        if max_bytes < 0:
            raise ValueError("max_bytes must not be negative.")

        with _open_object_parent_for_read(self._root, object_id) as custody:
            parent_descriptor = custody.prefix_descriptor
            descriptor = _open_object_file_at(parent_descriptor, object_id)
            try:
                content = _read_bounded(descriptor, maximum_bytes=max_bytes)
                _validate_object_file_custody(
                    custody,
                    object_id.value,
                    descriptor,
                )
            finally:
                os.close(descriptor)
        if content is None:
            return None
        if ObjectId.from_bytes(content) != object_id:
            raise ObjectStoreIntegrityError(f"stored object is corrupt: {object_id}.")
        return content

    def inspect_metadata(self, object_id: ObjectId) -> StoredObject:
        if self._windows_store is not None:
            return self._windows_store.inspect_metadata(object_id)
        with _open_object_parent_for_read(self._root, object_id) as custody:
            parent_descriptor = custody.prefix_descriptor
            descriptor = _open_object_file_at(parent_descriptor, object_id)
            try:
                size_bytes = os.fstat(descriptor).st_size
                _validate_object_file_custody(
                    custody,
                    object_id.value,
                    descriptor,
                )
            finally:
                os.close(descriptor)
        return StoredObject(object_id=object_id, size_bytes=size_bytes)

    def inspect(self, object_id: ObjectId) -> StoredObject:
        if self._windows_store is not None:
            return self._windows_store.inspect(object_id)
        content = self.get(object_id)
        return StoredObject(object_id=object_id, size_bytes=len(content))

    def exists(self, object_id: ObjectId) -> bool:
        if self._windows_store is not None:
            return self._windows_store.exists(object_id)
        try:
            with _open_object_parent_for_read(self._root, object_id) as custody:
                parent_descriptor = custody.prefix_descriptor
                descriptor = _open_object_file_at(parent_descriptor, object_id)
                try:
                    _validate_object_file_custody(
                        custody,
                        object_id.value,
                        descriptor,
                    )
                finally:
                    os.close(descriptor)
        except ObjectNotFoundError:
            return False
        return True

    def delete(self, object_id: ObjectId) -> bool:
        """Remove one exact local object without following filesystem links."""
        if self._windows_store is not None:
            return self._windows_store.delete(object_id)

        try:
            with _open_object_parent_for_read(self._root, object_id) as custody:
                parent_descriptor = custody.prefix_descriptor
                descriptor = _open_object_file_at(parent_descriptor, object_id)
                try:
                    _validate_object_file_custody(
                        custody,
                        object_id.value,
                        descriptor,
                    )
                    os.unlink(object_id.value, dir_fd=parent_descriptor)
                    deleted = os.fstat(descriptor)
                    if deleted.st_nlink != 0:
                        raise ObjectStoreIntegrityError(
                            "stored object custody changed during deletion."
                        )
                    _fsync_directory_descriptor(parent_descriptor)
                    _validate_object_parent_custody(custody)
                finally:
                    os.close(descriptor)
        except ObjectNotFoundError:
            return False
        return True


@contextmanager
def _open_object_parent_for_read(
    root: Path,
    object_id: ObjectId,
) -> Iterator[_ObjectParentCustody]:
    try:
        with _open_object_parent(
            root,
            object_id.value[:2],
            create=False,
        ) as custody:
            yield custody
    except FileNotFoundError:
        raise ObjectNotFoundError(f"object not found: {object_id}.") from None


@contextmanager
def _open_object_parent(
    root: Path,
    digest_prefix: str,
    *,
    create: bool,
) -> Iterator[_ObjectParentCustody]:
    root_descriptor = _open_directory(root)
    sha256_descriptor: int | None = None
    prefix_descriptor: int | None = None
    try:
        open_child = _open_or_create_durable_directory_at if create else _open_directory_at
        sha256_descriptor = open_child(root_descriptor, "sha256")
        prefix_descriptor = open_child(sha256_descriptor, digest_prefix)
        custody = _ObjectParentCustody(
            root=root,
            digest_prefix=digest_prefix,
            root_descriptor=root_descriptor,
            sha256_descriptor=sha256_descriptor,
            prefix_descriptor=prefix_descriptor,
        )
        _validate_object_parent_custody(custody)
        yield custody
    finally:
        if prefix_descriptor is not None:
            os.close(prefix_descriptor)
        if sha256_descriptor is not None:
            os.close(sha256_descriptor)
        os.close(root_descriptor)


def _validate_object_parent_custody(custody: _ObjectParentCustody) -> None:
    try:
        root_named = os.stat(custody.root, follow_symlinks=False)
        root_opened = os.fstat(custody.root_descriptor)
        sha256_named = os.stat(
            "sha256",
            dir_fd=custody.root_descriptor,
            follow_symlinks=False,
        )
        sha256_opened = os.fstat(custody.sha256_descriptor)
        prefix_named = os.stat(
            custody.digest_prefix,
            dir_fd=custody.sha256_descriptor,
            follow_symlinks=False,
        )
        prefix_opened = os.fstat(custody.prefix_descriptor)
    except OSError as error:
        raise ObjectStoreIntegrityError(
            "object store directory custody changed during access."
        ) from error
    for named, opened in (
        (root_named, root_opened),
        (sha256_named, sha256_opened),
        (prefix_named, prefix_opened),
    ):
        if (
            not stat.S_ISDIR(named.st_mode)
            or not stat.S_ISDIR(opened.st_mode)
            or _filesystem_identity(named) != _filesystem_identity(opened)
        ):
            raise ObjectStoreIntegrityError("object store directory custody changed during access.")


def _validate_object_file_custody(
    custody: _ObjectParentCustody,
    name: str,
    descriptor: int,
) -> None:
    _validate_regular_file_link_at(custody.prefix_descriptor, name, descriptor)
    _validate_object_parent_custody(custody)
    _validate_regular_file_link_at(custody.prefix_descriptor, name, descriptor)


def _validate_regular_file_link_at(
    parent_descriptor: int,
    name: str,
    descriptor: int,
    *,
    expected_identity: tuple[int, int] | None = None,
) -> None:
    try:
        named = os.stat(
            name,
            dir_fd=parent_descriptor,
            follow_symlinks=False,
        )
        opened = os.fstat(descriptor)
    except OSError as error:
        raise ObjectStoreIntegrityError("stored object custody changed during access.") from error
    if (
        not stat.S_ISREG(named.st_mode)
        or not stat.S_ISREG(opened.st_mode)
        or named.st_nlink != 1
        or opened.st_nlink != 1
        or _filesystem_identity(named) != _filesystem_identity(opened)
        or expected_identity is not None
        and _filesystem_identity(opened) != expected_identity
    ):
        raise ObjectStoreIntegrityError("stored object custody changed during access.")


def _validate_published_object_custody(
    custody: _ObjectParentCustody,
    name: str,
    expected_identity: tuple[int, int],
) -> None:
    try:
        descriptor = _open_regular_file_at(custody.prefix_descriptor, name)
    except (OSError, ObjectStoreIntegrityError) as error:
        raise ObjectStoreIntegrityError(
            "published object custody changed before acknowledgement."
        ) from error
    try:
        _validate_regular_file_link_at(
            custody.prefix_descriptor,
            name,
            descriptor,
            expected_identity=expected_identity,
        )
        _validate_object_parent_custody(custody)
        _validate_regular_file_link_at(
            custody.prefix_descriptor,
            name,
            descriptor,
            expected_identity=expected_identity,
        )
    finally:
        os.close(descriptor)


def _rollback_detached_publication(
    parent_descriptor: int,
    name: str,
    expected_identity: tuple[int, int],
) -> None:
    try:
        status = os.stat(
            name,
            dir_fd=parent_descriptor,
            follow_symlinks=False,
        )
    except FileNotFoundError:
        return
    except OSError as error:
        raise ObjectStoreIntegrityError(
            "detached object publication could not be inspected for rollback."
        ) from error
    if _filesystem_identity(status) != expected_identity:
        return
    try:
        os.unlink(name, dir_fd=parent_descriptor)
        _fsync_directory_descriptor(parent_descriptor)
    except OSError as error:
        raise ObjectStoreIntegrityError(
            "detached object publication rollback durability is unknown."
        ) from error


def _filesystem_identity(status: os.stat_result) -> tuple[int, int]:
    return status.st_dev, status.st_ino


def _open_or_create_durable_directory_at(parent_descriptor: int, name: str) -> int:
    try:
        descriptor = _open_directory_at(parent_descriptor, name)
    except FileNotFoundError:
        with suppress(FileExistsError):
            os.mkdir(
                name,
                mode=_PRIVATE_DIRECTORY_MODE,
                dir_fd=parent_descriptor,
            )
        descriptor = _open_directory_at(parent_descriptor, name)
    try:
        # Always repeat this acknowledgement. An earlier mkdir may have
        # succeeded while its parent fsync failed, leaving an existing but
        # not-yet-durably-acknowledged directory entry on retry.
        _fsync_directory_descriptor(parent_descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _open_directory(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    flags |= _required_open_flag("O_DIRECTORY")
    flags |= _required_open_flag("O_NOFOLLOW")
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        if error.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise NotADirectoryError(f"object store path is not a directory: {path}") from None
        raise
    try:
        status = os.fstat(descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    if not stat.S_ISDIR(status.st_mode):
        os.close(descriptor)
        raise NotADirectoryError(f"object store path is not a directory: {path}")
    return descriptor


def _open_directory_at(parent_descriptor: int, name: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    flags |= _required_open_flag("O_DIRECTORY")
    flags |= _required_open_flag("O_NOFOLLOW")
    try:
        descriptor = os.open(name, flags, dir_fd=parent_descriptor)
    except OSError as error:
        if error.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise NotADirectoryError(
                f"object store path component is not a directory: {name}"
            ) from None
        raise
    try:
        status = os.fstat(descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    if not stat.S_ISDIR(status.st_mode):
        os.close(descriptor)
        raise NotADirectoryError(f"object store path component is not a directory: {name}")
    return descriptor


def _try_open_regular_file_at(parent_descriptor: int, name: str) -> int | None:
    try:
        return _open_regular_file_at(parent_descriptor, name)
    except FileNotFoundError:
        return None


def _open_object_file_at(parent_descriptor: int, object_id: ObjectId) -> int:
    try:
        return _open_regular_file_at(parent_descriptor, object_id.value)
    except FileNotFoundError:
        raise ObjectNotFoundError(f"object not found: {object_id}.") from None


def _open_regular_file_at(parent_descriptor: int, name: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= _required_open_flag("O_NOFOLLOW")
    try:
        descriptor = os.open(name, flags, dir_fd=parent_descriptor)
    except OSError as error:
        if error.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise ObjectStoreIntegrityError(
                "stored object has unsafe filesystem custody."
            ) from None
        raise
    try:
        status = os.fstat(descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1:
        os.close(descriptor)
        raise ObjectStoreIntegrityError("stored object has unsafe filesystem custody.")
    return descriptor


def _write_temporary_file_at(
    directory_descriptor: int,
    content: bytes,
) -> _TemporaryObjectFile:
    for _ in range(_TEMPORARY_NAME_ATTEMPTS):
        name = f".tmp-{secrets.token_hex(16)}"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
        flags |= _required_open_flag("O_NOFOLLOW")
        try:
            descriptor = os.open(
                name,
                flags,
                _PRIVATE_FILE_MODE,
                dir_fd=directory_descriptor,
            )
        except FileExistsError:
            continue
        try:
            _write_all(descriptor, content)
            os.fsync(descriptor)
            _validate_regular_file_link_at(directory_descriptor, name, descriptor)
            identity = _filesystem_identity(os.fstat(descriptor))
        except BaseException:
            with suppress(OSError):
                os.unlink(name, dir_fd=directory_descriptor)
            raise
        finally:
            os.close(descriptor)
        return _TemporaryObjectFile(name=name, identity=identity)
    raise OSError(errno.EEXIST, "object-store temporary file could not be allocated")


def _write_all(descriptor: int, content: bytes) -> None:
    view = memoryview(content)
    written = 0
    while written < len(view):
        count = os.write(descriptor, view[written:])
        if count <= 0:
            raise OSError(errno.EIO, "object-store temporary write made no progress")
        written += count


def _read_all(descriptor: int) -> bytes:
    chunks: list[bytes] = []
    while chunk := os.read(descriptor, 1_048_576):
        chunks.append(chunk)
    return b"".join(chunks)


def _read_bounded(descriptor: int, *, maximum_bytes: int) -> bytes | None:
    content = bytearray()
    while len(content) <= maximum_bytes:
        chunk = os.read(descriptor, min(1_048_576, maximum_bytes + 1 - len(content)))
        if not chunk:
            return bytes(content)
        content.extend(chunk)
    return None


def _fsync_directory_descriptor(descriptor: int) -> None:
    try:
        os.fsync(descriptor)
    except OSError as error:
        if not _directory_fsync_is_unsupported(error):
            raise


def _directory_fsync_is_unsupported(error: OSError) -> bool:
    unsupported_errnos = frozenset(
        value
        for value in (
            errno.EINVAL,
            getattr(errno, "ENOTSUP", None),
            getattr(errno, "EOPNOTSUPP", None),
        )
        if value is not None
    )
    return error.errno in unsupported_errnos


def _required_open_flag(name: str) -> int:
    value = getattr(os, name, None)
    if type(value) is not int or value == 0:
        raise OSError(
            errno.ENOTSUP, f"required object-store filesystem flag is unavailable: {name}"
        )
    return value
