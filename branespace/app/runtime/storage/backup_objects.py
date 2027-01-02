"""Verified physical-file archive; no home tree or operational configuration copy."""

import hashlib
import json
import os
import stat
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID
from zipfile import ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.storage.files import _publish_bytes, _read_bytes
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import (
    MAX_OBJECT_REFERENCES,
    MAX_RETAINED_RECORDS,
    BackupCapacityExceeded,
    CoreStorageUnavailable,
)

PAGE_SIZE = 100


@contextmanager
def private_archive_directory(path: Path):
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import private_directory

        with private_directory(path) as directory:
            yield directory
        return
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
    if type(values) not in {tuple, list}:
        raise CoreStorageUnavailable("Backup object roster is invalid.")
    if len(values) > MAX_OBJECT_REFERENCES:
        raise BackupCapacityExceeded("Backup exceeds its supported object-reference limit.")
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
    schema: int = 2

    def __post_init__(self):
        if (
            type(self.schema) is not int
            or self.schema != 2
            or type(self.page_digests) is not tuple
            or type(self.excluded_resources) is not tuple
            or len(self.excluded_resources) > MAX_RETAINED_RECORDS
        ):
            raise CoreStorageUnavailable("Backup object manifest is invalid.")
        if type(self.total_bytes) is not int or self.total_bytes < 0:
            raise CoreStorageUnavailable("Backup object manifest byte count is invalid.")
        for field in (self.reference_count, self.object_count):
            if type(field) is not int or not 0 <= field <= MAX_OBJECT_REFERENCES:
                raise CoreStorageUnavailable("Backup object manifest exceeds its supported limit.")
        if self.object_count > self.reference_count:
            raise CoreStorageUnavailable("Backup object count exceeds its references.")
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
    exclusions = frozenset(exclusions)
    return tuple(sorted({digest for resource, digest in roster if resource not in exclusions}))


def capture_objects(home: Path, directory: Path, roster, *, excluded_resources=()):
    roster = _roster(roster)
    exclusions = tuple(sorted(set(excluded_resources)))
    for resource in exclusions:
        _uuid(resource)
    source = LocalObjectStore(root=home / "objects")
    total, count, pages = 0, 0, []
    with private_archive_directory(directory) as descriptor:
        with _zip_archive(descriptor, create=True) as archive:
            for digest in _objects(roster, exclusions):
                object_id = ObjectId(digest)
                metadata = source.inspect_metadata(object_id)
                member = ZipInfo(digest)
                member.file_size = metadata.size_bytes
                member.external_attr = (stat.S_IFREG | 0o600) << 16
                with archive.open(member, "w", force_zip64=True) as output:
                    stored = source.export_to(object_id, output)
                if stored.object_id != object_id or stored.size_bytes != metadata.size_bytes:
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
    target = LocalObjectStore(root=home / "objects")
    required, total = _objects(roster, exclusions), 0
    with _validated_object_archive(directory, manifest, roster) as archive:
        for digest in required:
            member = archive.getinfo(digest)
            with archive.open(member) as source:
                stored = target.import_from(ObjectId(digest), source, size_bytes=member.file_size)
            total += stored.size_bytes
    return len(required), total


@contextmanager
def _validated_object_archive(directory, manifest, roster):
    with private_archive_directory(directory) as descriptor, _zip_archive(descriptor) as archive:
        members = archive.infolist()
        expected = set(_objects(roster, manifest.excluded_resources))
        if (
            len(members) != len(expected)
            or {item.filename for item in members} != expected
            or sum(item.file_size for item in members) != manifest.total_bytes
            or any(
                item.is_dir()
                or item.flag_bits & 1
                or item.compress_type != ZIP_STORED
                or stat.S_IFMT(item.external_attr >> 16) != stat.S_IFREG
                for item in members
            )
        ):
            raise CoreStorageUnavailable("Backup ZIP contents differ from its manifest.")
        yield archive


def verify_objects(directory: Path, manifest: ObjectArchiveManifest):
    """Stream-check every archived physical file without writing to a home."""
    roster = inspect_object_roster(directory, manifest)
    total = 0
    with _validated_object_archive(directory, manifest, roster) as archive:
        for identity in _objects(roster, manifest.excluded_resources):
            digest, size = hashlib.sha256(), 0
            with archive.open(identity) as source:
                while chunk := source.read(1024 * 1024):
                    digest.update(chunk)
                    size += len(chunk)
            if digest.hexdigest() != identity or size != archive.getinfo(identity).file_size:
                raise CoreStorageUnavailable(
                    "Backup physical file differs from its content digest."
                )
            total += size
    if total != manifest.total_bytes:
        raise CoreStorageUnavailable("Backup physical file set is incomplete.")
    return len(_objects(roster, manifest.excluded_resources)), total


@contextmanager
def _zip_archive(directory_descriptor, *, create=False):
    if os.name == "nt":
        from branespace.bootstrap.windows.streams import private_binary_file

        try:
            with (
                private_binary_file(directory_descriptor, "objects.zip", create=create) as stream,
                ZipFile(stream, "w" if create else "r", allowZip64=True) as archive,
            ):
                yield archive
        except BadZipFile:
            raise CoreStorageUnavailable("Backup ZIP is incomplete or corrupt.") from None
        return
    flags = os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    flags |= os.O_RDWR | os.O_CREAT | os.O_EXCL if create else os.O_RDONLY
    descriptor = os.open("objects.zip", flags, 0o600, dir_fd=directory_descriptor)
    original = os.fstat(descriptor)
    identity = original.st_dev, original.st_ino

    def require_custody():
        named = os.stat("objects.zip", dir_fd=directory_descriptor, follow_symlinks=False)
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or not stat.S_ISREG(named.st_mode)
            or opened.st_nlink != 1
            or named.st_nlink != 1
            or opened.st_uid != os.getuid()
            or stat.S_IMODE(opened.st_mode) != 0o600
            or (named.st_dev, named.st_ino) != identity
            or not create
            and (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns)
            != (original.st_size, original.st_mtime_ns, original.st_ctime_ns)
        ):
            raise CoreStorageUnavailable("Backup ZIP custody changed.")

    try:
        require_custody()
        with os.fdopen(descriptor, "r+b" if create else "rb", closefd=False) as stream:
            with ZipFile(stream, "w" if create else "r", allowZip64=True) as archive:
                yield archive
            if create:
                stream.flush()
                os.fsync(descriptor)
                os.fsync(directory_descriptor)
            require_custody()
    except BaseException as error:
        if create:
            try:
                named = os.stat("objects.zip", dir_fd=directory_descriptor, follow_symlinks=False)
                if (named.st_dev, named.st_ino) == identity:
                    os.unlink("objects.zip", dir_fd=directory_descriptor)
                    os.fsync(directory_descriptor)
            except FileNotFoundError:
                pass
        if isinstance(error, BadZipFile):
            raise CoreStorageUnavailable("Backup ZIP is incomplete or corrupt.") from None
        raise
    finally:
        os.close(descriptor)
