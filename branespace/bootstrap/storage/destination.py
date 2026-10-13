"""Private bounded destination bytes whose exact digest belongs to the boot binding."""

import hashlib
from pathlib import Path

from branespace.bootstrap.storage.files import _directory, _publish_bytes, _read_bytes
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

DESTINATION_FILENAME = "core-storage.destination.json"
DESTINATION_REFERENCE = "config/" + DESTINATION_FILENAME


def publish_destination(home: Path, contents: bytes) -> str:
    with _directory(home, create_lock=True) as directory:
        existing = _read_bytes(directory, DESTINATION_FILENAME, max_bytes=32768)
        if existing is None:
            _publish_bytes(directory, DESTINATION_FILENAME, contents, max_bytes=32768)
        elif existing != contents:
            raise CoreStorageUnavailable("Core destination differs from its explicit setup intent.")
    return hashlib.sha256(contents).hexdigest()


def read_destination(home: Path, expected_digest: str) -> bytes:
    with _directory(home) as directory:
        contents = _read_bytes(directory, DESTINATION_FILENAME, max_bytes=32768)
    if contents is None or hashlib.sha256(contents).hexdigest() != expected_digest:
        raise CoreStorageUnavailable("Core destination differs from its admitted binding.")
    return contents
