"""Exact text-profile object archive; no home tree or operational configuration copy."""

import hashlib
import json
import os
import stat
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.storage.files import _publish_bytes, _read_bytes
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

MAX_REFERENCES = 10_000
MAX_OBJECT_BYTES = 1_048_576
MAX_TOTAL_BYTES = 67_108_864
PAGE_SIZE = 100


@contextmanager
def private_archive_directory(path: Path):
    descriptor = None
    try:
        if not path.is_absolute() or path.resolve(strict=True) != path:
            raise CoreStorageUnavailable("Backup directory path custody is invalid.")
        descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW)
        status = os.fstat(descriptor)
        if stat.S_IMODE(status.st_mode) != 0o700 or status.st_uid != os.getuid():
            raise CoreStorageUnavailable("Backup directory must be private.")
        yield descriptor
        named = path.lstat()
        if (status.st_dev, status.st_ino) != (named.st_dev, named.st_ino):
            raise CoreStorageUnavailable("Backup directory custody changed.")
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _uuid(value):
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except ValueError, TypeError, AttributeError:
        raise CoreStorageUnavailable("Backup resource identity is invalid.") from None


def _roster(values):
    if type(values) not in {tuple, list} or len(values) > MAX_REFERENCES:
        raise CoreStorageUnavailable("Backup exceeds its qualified object-reference limit.")
    result = []
    for item in values:
        if type(item) not in {tuple, list} or len(item) != 2:
            raise CoreStorageUnavailable("Backup object roster is invalid.")
        resource_id, digest = item
        _uuid(resource_id)
        ObjectId(digest)
        result.append((resource_id, digest))
    if result != sorted(set(result)):
        raise CoreStorageUnavailable("Backup object roster is not canonical.")
    return tuple(result)


@dataclass(frozen=True, slots=True)
class ObjectArchiveManifest:
    page_digests: tuple[str, ...]
    reference_count: int
    object_count: int
    total_bytes: int
    excluded_resources: tuple[str, ...]
    schema: int = 1

    def __post_init__(self):
        if (
            type(self.schema) is not int
            or self.schema != 1
            or type(self.page_digests) is not tuple
            or len(self.page_digests) > 100
            or type(self.excluded_resources) is not tuple
            or len(self.excluded_resources) > MAX_REFERENCES
        ):
            raise CoreStorageUnavailable("Backup object manifest is invalid.")
        for field, maximum in (
            (self.reference_count, MAX_REFERENCES),
            (self.object_count, MAX_REFERENCES),
            (self.total_bytes, MAX_TOTAL_BYTES),
        ):
            if type(field) is not int or not 0 <= field <= maximum:
                raise CoreStorageUnavailable("Backup object manifest exceeds its qualified limit.")
        if len(self.page_digests) != (self.reference_count + PAGE_SIZE - 1) // PAGE_SIZE:
            raise CoreStorageUnavailable("Backup object manifest is incomplete.")
        for digest in self.page_digests:
            ObjectId(digest)
        for resource in self.excluded_resources:
            _uuid(resource)
        if tuple(sorted(set(self.excluded_resources))) != self.excluded_resources:
            raise CoreStorageUnavailable("Backup exclusions are not canonical.")

    def payload(self):
        return asdict(self)

    @classmethod
    def from_payload(cls, value):
        try:
            return cls(
                **{
                    **value,
                    "page_digests": tuple(value["page_digests"]),
                    "excluded_resources": tuple(value["excluded_resources"]),
                }
            )
        except TypeError, ValueError, KeyError:
            raise CoreStorageUnavailable("Backup object manifest is invalid.") from None


def _objects(roster, exclusions):
    return tuple(sorted({digest for resource, digest in roster if resource not in exclusions}))


def capture_objects(home: Path, directory: Path, roster, *, excluded_resources=()):
    roster = _roster(roster)
    exclusions = tuple(sorted(set(excluded_resources)))
    for resource in exclusions:
        _uuid(resource)
    source, target = (
        LocalObjectStore(root=home / "objects"),
        LocalObjectStore(root=directory / "objects"),
    )
    total, count, pages = 0, 0, []
    with private_archive_directory(directory) as descriptor:
        with suppress(FileExistsError):
            os.mkdir("objects", mode=0o700, dir_fd=descriptor)
        with private_archive_directory(directory / "objects") as object_directory:
            os.fsync(object_directory)
        os.fsync(descriptor)
        for digest in _objects(roster, exclusions):
            object_id = ObjectId(digest)
            metadata = source.inspect_metadata(object_id)
            if (
                metadata.size_bytes > MAX_OBJECT_BYTES
                or total + metadata.size_bytes > MAX_TOTAL_BYTES
            ):
                raise CoreStorageUnavailable("Backup exceeds its qualified content byte limits.")
            content = source.get_bounded(object_id, max_bytes=MAX_OBJECT_BYTES)
            if content is None or len(content) != metadata.size_bytes:
                raise CoreStorageUnavailable("Backup content changed during capture.")
            stored = target.put(content)
            if stored.object_id != object_id:
                raise CoreStorageUnavailable("Backup content publication differs.")
            total += stored.size_bytes
            count += 1
        for start in range(0, len(roster), PAGE_SIZE):
            raw = json.dumps(roster[start : start + PAGE_SIZE], separators=(",", ":")).encode()
            page = start // PAGE_SIZE
            filename = f"objects-{page:06}.json"
            if _read_bytes(descriptor, filename, max_bytes=65536) is not None:
                raise CoreStorageUnavailable("Backup object roster has already been published.")
            _publish_bytes(descriptor, filename, raw, max_bytes=65536)
            pages.append(hashlib.sha256(raw).hexdigest())
    return ObjectArchiveManifest(tuple(pages), len(roster), count, total, exclusions)


def inspect_object_roster(directory: Path, manifest: ObjectArchiveManifest):
    values = []
    with private_archive_directory(directory) as descriptor:
        for page, digest in enumerate(manifest.page_digests):
            raw = _read_bytes(descriptor, f"objects-{page:06}.json", max_bytes=65536)
            if raw is None or hashlib.sha256(raw).hexdigest() != digest:
                raise CoreStorageUnavailable(
                    "Backup object roster differs from retained provenance."
                )
            try:
                records = json.loads(raw)
                if type(records) is not list or not 1 <= len(records) <= PAGE_SIZE:
                    raise ValueError
            except ValueError, TypeError, UnicodeError:
                raise CoreStorageUnavailable("Backup object roster is malformed.") from None
            values.extend(records)
    roster = _roster(values)
    if (
        len(roster) != manifest.reference_count
        or len(_objects(roster, manifest.excluded_resources)) != manifest.object_count
    ):
        raise CoreStorageUnavailable("Backup object roster is incomplete.")
    return roster


def restore_objects(
    home: Path, directory: Path, manifest: ObjectArchiveManifest, *, excluded_resources
):
    """Content-addressed puts may settle after interruption; they cannot replay native replacement."""
    exclusions = frozenset(excluded_resources)
    if not set(manifest.excluded_resources).issubset(exclusions):
        raise CoreStorageUnavailable("Restoration cannot discard a prior permanent deletion.")
    roster = inspect_object_roster(directory, manifest)
    source, target = (
        LocalObjectStore(root=directory / "objects"),
        LocalObjectStore(root=home / "objects"),
    )
    required, total = _objects(roster, exclusions), 0
    with private_archive_directory(directory):
        for digest in required:
            object_id = ObjectId(digest)
            metadata = source.inspect_metadata(object_id)
            if (
                metadata.size_bytes > MAX_OBJECT_BYTES
                or total + metadata.size_bytes > MAX_TOTAL_BYTES
            ):
                raise CoreStorageUnavailable("Restored content exceeds its qualified byte limits.")
            content = source.get_bounded(object_id, max_bytes=MAX_OBJECT_BYTES)
            if content is None or len(content) != metadata.size_bytes:
                raise CoreStorageUnavailable("Backup content changed during restoration.")
            if target.put(content).object_id != object_id or target.inspect(
                object_id
            ).size_bytes != len(content):
                raise CoreStorageUnavailable("Restored content readback differs.")
            total += len(content)
    return len(required), total
