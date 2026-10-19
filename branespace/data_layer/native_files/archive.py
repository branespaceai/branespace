"""Private binary streams shared by the four server-database archive adapters."""

import os
import stat
from contextlib import contextmanager
from pathlib import Path

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

_ERROR = "Native database archive custody is unavailable."


@contextmanager
def private_archive(path, *, create=False):
    """Retain a private, exclusively created archive or an existing read-only file.

    The stream is unbuffered because native children share its descriptor offset.
    Archive contents are streamed by the adapter; this primitive imposes no size
    limit and never removes uncertain or incomplete output.
    """
    if not isinstance(path, Path) or not path.is_absolute():
        raise CoreStorageUnavailable("Native archive requires an absolute protected path.")
    mode = "r+b" if create else "rb"
    if os.name == "nt":
        from .windows import private_database_file

        # The retained Windows context owns the descriptor and checks the
        # live file/parent identity after the Python stream has closed.
        with (
            private_database_file(path, create=create) as (descriptor, require_held),
            os.fdopen(descriptor, mode, buffering=0, closefd=False) as stream,
        ):
            require_held()
            yield stream
        return
    flags = os.O_NOFOLLOW | os.O_NONBLOCK
    flags |= os.O_RDWR | os.O_CREAT | os.O_EXCL if create else os.O_RDONLY
    descriptor = None
    try:
        descriptor = os.open(path, flags, 0o600)
        facts = os.fstat(descriptor)
        if (
            not stat.S_ISREG(facts.st_mode)
            or facts.st_uid != os.getuid()
            or facts.st_mode & 0o077
            or facts.st_nlink != 1
        ):
            raise CoreStorageUnavailable(_ERROR)
        with os.fdopen(descriptor, mode, buffering=0) as stream:
            descriptor = None
            yield stream
    except OSError:
        raise CoreStorageUnavailable(_ERROR) from None
    finally:
        if descriptor is not None:
            os.close(descriptor)
