"""Streaming backup I/O for the existing local immutable-object store.

The backup owner coordinates database maintenance and archive publication.
These helpers retain local file custody and content-address verification.
"""

import hashlib
import os
from contextlib import contextmanager

from branespace.bootstrap.home.paths import _fsync_directory_descriptor
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectStoreIntegrityError,
    StoredObject,
)

from .store import (
    _open_object_file_at,
    _open_object_parent,
    _open_object_parent_for_read,
    _rollback_detached_publication,
    _try_open_regular_file_at,
    _validate_object_file_custody,
    _validate_published_object_custody,
    _validate_regular_file_link_at,
    _write_all,
    _write_temporary_file_at,
)

_CHUNK_BYTES = 1_048_576


def _stamp(descriptor):
    value = os.fstat(descriptor)
    return value.st_size, value.st_mtime_ns, value.st_ctime_ns


def _stream(read, object_id, expected_size, *, write=None):
    digest, size = hashlib.sha256(), 0
    while chunk := read(min(_CHUNK_BYTES, expected_size + 1 - size)):
        size += len(chunk)
        if size > expected_size:
            raise ObjectStoreIntegrityError("Object size changed during transfer.")
        digest.update(chunk)
        if write is not None:
            write(chunk)
    if size != expected_size or digest.hexdigest() != object_id.value:
        raise ObjectStoreIntegrityError("Transferred bytes differ from the object address or size.")
    return size


def export_object(store, object_id, destination):
    """Stream verified bytes into a binary archive member; no whole-file allocation."""
    with _open_object_parent_for_read(store._root, object_id) as custody:
        descriptor = _open_object_file_at(custody.prefix_descriptor, object_id)
        try:
            before = _stamp(descriptor)

            def write(chunk):
                if destination.write(chunk) != len(chunk):
                    raise OSError("Archive member write did not complete.")

            size = _stream(
                lambda count: os.read(descriptor, count), object_id, before[0], write=write
            )
            if before != _stamp(descriptor):
                raise ObjectStoreIntegrityError("Source object changed during archive capture.")
            _validate_object_file_custody(custody, object_id.value, descriptor)
            return StoredObject(object_id, size)
        finally:
            os.close(descriptor)


def _verify_existing(custody, object_id, size):
    descriptor = _try_open_regular_file_at(custody.prefix_descriptor, object_id.value)
    if descriptor is None:
        return False
    try:
        before = _stamp(descriptor)
        _stream(lambda count: os.read(descriptor, count), object_id, size)
        if before != _stamp(descriptor):
            raise ObjectStoreIntegrityError("Existing object changed during restoration.")
        os.fsync(descriptor)
        _validate_object_file_custody(custody, object_id.value, descriptor)
        _fsync_directory_descriptor(custody.prefix_descriptor)
        _validate_object_file_custody(custody, object_id.value, descriptor)
        return True
    finally:
        os.close(descriptor)


@contextmanager
def _temporary(custody):
    temporary = _write_temporary_file_at(custody.prefix_descriptor, b"")
    descriptor = None
    try:
        descriptor = os.open(
            temporary.name,
            os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=custody.prefix_descriptor,
        )
        _validate_regular_file_link_at(
            custody.prefix_descriptor,
            temporary.name,
            descriptor,
            expected_identity=temporary.identity,
        )
        yield descriptor, temporary
    finally:
        if descriptor is not None:
            os.close(descriptor)
        _rollback_detached_publication(
            custody.prefix_descriptor, temporary.name, temporary.identity
        )


def import_object(store, object_id, source, *, size_bytes):
    """Verify and publish one expected member without replacing any existing object."""
    if type(object_id) is not ObjectId or type(size_bytes) is not int or size_bytes < 0:
        raise TypeError("Object restoration requires a content address and nonnegative size.")
    with _open_object_parent(store._root, object_id.value[:2], create=True) as target:
        if _verify_existing(target, object_id, size_bytes):
            # Read the archive too: an existing good object cannot hide corrupt backup bytes.
            _stream(source.read, object_id, size_bytes)
            return StoredObject(object_id, size_bytes)
        with _temporary(target) as (output, temporary):
            _stream(
                source.read,
                object_id,
                size_bytes,
                write=lambda chunk: _write_all(output, chunk),
            )
            os.fsync(output)
            os.lseek(output, 0, os.SEEK_SET)
            _stream(lambda count: os.read(output, count), object_id, size_bytes)
            _validate_object_file_custody(target, temporary.name, output)
            try:
                os.link(
                    temporary.name,
                    object_id.value,
                    src_dir_fd=target.prefix_descriptor,
                    dst_dir_fd=target.prefix_descriptor,
                    follow_symlinks=False,
                )
            except FileExistsError:
                if not _verify_existing(target, object_id, size_bytes):
                    raise ObjectStoreIntegrityError(
                        "Concurrent object publication disappeared."
                    ) from None
            else:
                os.unlink(temporary.name, dir_fd=target.prefix_descriptor)
                try:
                    _fsync_directory_descriptor(target.prefix_descriptor)
                    _validate_published_object_custody(target, object_id.value, temporary.identity)
                except BaseException:
                    _rollback_detached_publication(
                        target.prefix_descriptor, object_id.value, temporary.identity
                    )
                    raise
    return StoredObject(object_id, size_bytes)
