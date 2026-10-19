"""Streaming access to exact private Windows bootstrap files, with no byte cap."""

import os
from contextlib import contextmanager

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .custody import WindowsBootstrapDirectory, _component, _private


@contextmanager
def private_binary_file(directory, filename: str, *, create: bool = False):
    """Retain native custody while ZipFile uses a non-inheritable binary stream."""
    import msvcrt

    if type(directory) is not WindowsBootstrapDirectory:
        raise CoreStorageUnavailable("Backup file custody is invalid.")
    directory.require()
    _component(filename)
    api = directory.api
    handle = descriptor = None
    remove_created = False
    try:
        with api.security.descriptor("mutable") as security:
            handle = api.open(
                directory.handle,
                filename,
                directory=False,
                create=create,
                writable=create,
                removable=create,
                exclusive=create,
                descriptor=security if create else None,
            )
        remove_created = create
        before = _private(api, handle)
        flags = os.O_BINARY | os.O_NOINHERIT | (os.O_RDWR if create else os.O_RDONLY)
        # Ownership transfers to the CRT only after this call succeeds. Closing
        # the descriptor below also closes the HANDLE; never close it twice.
        descriptor = msvcrt.open_osfhandle(handle, flags)
        with os.fdopen(descriptor, "r+b" if create else "rb", closefd=False) as stream:
            yield stream
            if create:
                stream.flush()
                api.flush(handle)
            after = _private(api, handle)
            if before.identity != after.identity or not create and before != after:
                raise CoreStorageUnavailable("Backup file custody changed.")
            directory.require()
        remove_created = False
    finally:
        try:
            if handle is not None and remove_created:
                # Creation is exclusive and delete sharing is denied. Delete
                # this exact incomplete file, never a newly resolved path.
                api.delete(handle)
        finally:
            if descriptor is not None:
                os.close(descriptor)
            elif handle is not None:
                api.close(handle)
        if create and handle is not None:
            directory.flush()
