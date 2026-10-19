"""Private content-addressed physical files; relational records stay in the selected DB."""

import hashlib
import io
import os
import secrets
from contextlib import ExitStack, contextmanager

from branespace.bootstrap.windows.custody import (
    WindowsBootstrapDirectory,
    _absolute,
    _new_directory,
    _private,
)
from branespace.bootstrap.windows.files import WindowsBootstrapApi
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    StoredObject,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

_ERROR = "Local object custody is unavailable or has changed."
_CHUNK = 1024 * 1024


@contextmanager
def _parent(root, object_id, *, create=False):
    if type(object_id) is not ObjectId:
        raise TypeError("Object operations require a content address.")
    api = WindowsBootstrapApi()
    admitted = False
    try:
        with _absolute(api, root, create=create) as parent, ExitStack() as stack:
            for name in ("sha256", object_id.value[:2]):
                try:
                    child = api.open(parent, name, directory=True, writable=True)
                except FileNotFoundError:
                    if not create:
                        raise
                    child = _new_directory(api, parent, name)
                stack.callback(api.close, child)
                _private(api, child)
                parent = child
            directory = WindowsBootstrapDirectory(api, parent)
            try:
                admitted = True
                yield directory
                directory.require()
            finally:
                directory.active = False
    except FileNotFoundError as error:
        if admitted:
            raise
        raise ObjectNotFoundError(str(object_id)) from error
    except (OSError, CoreStorageUnavailable) as error:
        if admitted:
            raise
        raise ObjectStoreIntegrityError(_ERROR) from error


@contextmanager
def _stream_handle(api, handle, *, writable=False):
    """Take ownership of one native handle; the CRT closes it exactly once."""
    import msvcrt

    descriptor = None
    try:
        flags = os.O_BINARY | os.O_NOINHERIT | (os.O_RDWR if writable else os.O_RDONLY)
        descriptor = msvcrt.open_osfhandle(handle, flags)
        with os.fdopen(descriptor, "r+b" if writable else "rb", closefd=False) as stream:
            yield stream
    finally:
        if descriptor is None:
            api.close(handle)
        else:
            os.close(descriptor)


@contextmanager
def _read(directory, object_id, *, synchronize=False):
    api = directory.api
    try:
        handle = api.open(
            directory.handle,
            object_id.value,
            directory=False,
            writable=synchronize,
            exclusive=synchronize,
        )
    except FileNotFoundError as error:
        raise ObjectNotFoundError(str(object_id)) from error
    except OSError as error:
        raise ObjectStoreIntegrityError(_ERROR) from error
    with _stream_handle(api, handle, writable=synchronize) as stream:
        try:
            before = _private(api, handle)
        except (OSError, CoreStorageUnavailable) as error:
            raise ObjectStoreIntegrityError(_ERROR) from error
        yield stream, before.size
        try:
            if synchronize:
                api.flush(handle)
                directory.flush()
            if _private(api, handle) != before:
                raise ObjectStoreIntegrityError(_ERROR)
            directory.require()
        except (OSError, CoreStorageUnavailable) as error:
            raise ObjectStoreIntegrityError(_ERROR) from error


def _copy(source, object_id, size_bytes, destination=None):
    digest, count = hashlib.sha256(), 0
    while block := source.read(min(_CHUNK, size_bytes + 1 - count)):
        count += len(block)
        if count > size_bytes:
            raise ObjectStoreIntegrityError("Object exceeds its declared size.")
        digest.update(block)
        if destination is not None and destination.write(block) != len(block):
            raise OSError("Object transfer did not complete its write.")
    if count != size_bytes or digest.hexdigest() != object_id.value:
        raise ObjectStoreIntegrityError("Object bytes differ from their content address or size.")


def _verify_existing(directory, object_id, size_bytes):
    try:
        with _read(directory, object_id, synchronize=True) as (stream, actual_size):
            if actual_size != size_bytes:
                raise ObjectStoreIntegrityError("Existing object has a different size.")
            _copy(stream, object_id, size_bytes)
        return True
    except ObjectNotFoundError:
        return False


def _publish(directory, object_id, source, size_bytes):
    api = directory.api
    temporary = f".{object_id.value}.{secrets.token_hex(16)}.tmp"
    with api.security.descriptor("mutable") as security:
        handle = api.open(
            directory.handle,
            temporary,
            directory=False,
            create=True,
            removable=True,
            exclusive=True,
            descriptor=security,
        )
    remove_temporary = True
    try:
        with _stream_handle(api, handle, writable=True) as output:
            try:
                _private(api, handle)
                _copy(source, object_id, size_bytes, output)
                output.flush()
                api.flush(handle)
                output.seek(0)
                _copy(output, object_id, size_bytes)
                _private(api, handle)
                # A lost rename acknowledgement may already have published the
                # object. Retain it for exact hash reconciliation; never delete
                # it merely because the caller did not receive success.
                remove_temporary = False
                if not api.publish(handle, directory.handle, object_id.value, replace=False):
                    remove_temporary = True
            finally:
                if remove_temporary:
                    api.delete(handle)
    finally:
        directory.flush()
    if not _verify_existing(directory, object_id, size_bytes):
        raise ObjectStoreIntegrityError("Published object is missing.")


class WindowsLocalObjectStore:
    def __init__(self, *, root):
        self.root = root

    def put(self, content):
        return self.import_from(
            ObjectId.from_bytes(content), io.BytesIO(content), size_bytes=len(content)
        )

    def import_from(self, object_id, source, *, size_bytes):
        if type(object_id) is not ObjectId or type(size_bytes) is not int or size_bytes < 0:
            raise TypeError("Object restoration requires a content address and nonnegative size.")
        with _parent(self.root, object_id, create=True) as directory:
            if _verify_existing(directory, object_id, size_bytes):
                _copy(source, object_id, size_bytes)
            else:
                _publish(directory, object_id, source, size_bytes)
        return StoredObject(object_id, size_bytes)

    def export_to(self, object_id, destination):
        with (
            _parent(self.root, object_id) as directory,
            _read(directory, object_id) as (stream, size),
        ):
            _copy(stream, object_id, size, destination)
        return StoredObject(object_id, size)

    def get(self, object_id):
        output = io.BytesIO()
        self.export_to(object_id, output)
        return output.getvalue()

    def get_bounded(self, object_id, *, max_bytes):
        if type(max_bytes) is not int or max_bytes < 0:
            raise ValueError("max_bytes must be a nonnegative integer.")
        with (
            _parent(self.root, object_id) as directory,
            _read(directory, object_id) as (stream, size),
        ):
            if size > max_bytes:
                return None
            output = io.BytesIO()
            _copy(stream, object_id, size, output)
            return output.getvalue()

    def inspect_metadata(self, object_id):
        with _parent(self.root, object_id) as directory, _read(directory, object_id) as (_, size):
            return StoredObject(object_id, size)

    def inspect(self, object_id):
        with (
            _parent(self.root, object_id) as directory,
            _read(directory, object_id) as (stream, size),
        ):
            _copy(stream, object_id, size)
            return StoredObject(object_id, size)

    def exists(self, object_id):
        try:
            self.inspect_metadata(object_id)
            return True
        except ObjectNotFoundError:
            return False

    def delete(self, object_id):
        try:
            with _parent(self.root, object_id) as directory:
                api = directory.api
                try:
                    handle = api.open(
                        directory.handle,
                        object_id.value,
                        directory=False,
                        removable=True,
                        exclusive=True,
                    )
                except FileNotFoundError:
                    return False
                with ExitStack() as stack:
                    stack.callback(api.close, handle)
                    _private(api, handle)
                    api.delete(handle)
                directory.flush()
        except ObjectNotFoundError:
            return False
        return True
