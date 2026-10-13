"""Native bounded non-secret coordinate input; the selected adapter validates its schema."""

import json
import os
import stat
from pathlib import Path

from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def load_destination_bytes(path: Path) -> bytes:
    descriptor = None
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.getuid()
            or before.st_nlink != 1
            or stat.S_IMODE(before.st_mode) != 0o600
            or not 0 < before.st_size <= 32768
        ):
            raise ValueError
        raw = os.read(descriptor, 32769)
        after, named = os.fstat(descriptor), path.lstat()
        if (
            (before.st_dev, before.st_ino) != (named.st_dev, named.st_ino)
            or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
            != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            or len(raw) != before.st_size
        ):
            raise ValueError
        value = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
        if type(value) is not dict:
            raise ValueError
        canonical = (
            json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
        ).encode()
        if len(canonical) > 32768:
            raise ValueError
        return canonical
    except OSError, ValueError, TypeError, RecursionError:
        raise CoreStorageUnavailable(
            "Storage destination setup file is unavailable or invalid."
        ) from None
    finally:
        if descriptor is not None:
            os.close(descriptor)
