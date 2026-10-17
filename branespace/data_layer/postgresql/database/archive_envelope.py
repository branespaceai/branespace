"""Bounded inert native-object metadata surrounding a PostgreSQL custom archive."""

import json
import time

from branespace.data_layer.postgresql.database.native_catalog import validate_manifest
from branespace.data_layer.postgresql.extensions.record_recovery import (
    validate_manifest as validate_records,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

MAGIC = b"BRANESPACE-PG-ARCHIVE-2\n"
MAX_MANIFEST = 1024 * 1024


def _copy(source, target, deadline):
    while True:
        if time.monotonic() >= deadline:
            raise CoreStorageUnavailable("Native archive deadline elapsed.")
        data = source.read(1024 * 1024)
        if not data:
            return
        target.write(data)


def pack(native, archive, objects, deadline, *, records=()):
    metadata = {"native_vectors": objects, "record_fields": list(records)}
    _validate(metadata)
    raw = json.dumps(metadata, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_MANIFEST:
        raise CoreStorageUnavailable("Native archive manifest exceeds its bound.")
    archive.write(MAGIC)
    archive.write(len(raw).to_bytes(4, "big"))
    archive.write(raw)
    native.seek(0)
    _copy(native, archive, deadline)


def unpack(archive, native, deadline):
    archive.seek(0)
    if archive.read(len(MAGIC)) != MAGIC:
        raise CoreStorageUnavailable("Native PostgreSQL archive format is unsupported.")
    raw_size = archive.read(4)
    if len(raw_size) != 4 or not 2 <= (size := int.from_bytes(raw_size, "big")) <= MAX_MANIFEST:
        raise CoreStorageUnavailable("Native archive manifest length is invalid.")
    raw = archive.read(size)
    if len(raw) != size:
        raise CoreStorageUnavailable("Native archive manifest is truncated.")
    try:
        objects = json.loads(raw)
        _validate(objects)
        if (
            json.dumps(objects, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
            != raw
        ):
            raise ValueError
    except ValueError, TypeError:
        raise CoreStorageUnavailable("Native archive manifest is invalid.") from None
    _copy(archive, native, deadline)
    native.seek(0)
    return objects


def _validate(metadata):
    if type(metadata) is not dict or set(metadata) != {"native_vectors", "record_fields"}:
        raise CoreStorageUnavailable("Native archive manifest is invalid.")
    validate_manifest(metadata["native_vectors"])
    validate_records(metadata["record_fields"])
