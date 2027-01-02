"""Protected backup manifests bind native snapshots, content objects and complete review."""

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID, uuid4

from branespace.bootstrap.storage.files import _publish_bytes, _read_bytes
from branespace.bootstrap.storage.history import RetainedCoreBackup, _admission, _payload
from branespace.kernel.domain.substrate.storage import (
    BackupCapacityExceeded,
    CoreRestoreRetention,
    CoreStorageFingerprint,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)

from .backup_configuration import ConfigurationArchive
from .backup_objects import ObjectArchiveManifest, capture_objects, private_archive_directory

_MANIFEST = "manifest.json"
# Includes table counts, page digests, retention chunks and deletion exclusions.
_MAX_MANIFEST_BYTES = 512 * 1024
_REVIEW_PART_BYTES = 60_000
_MAX_REVIEW_BYTES = 8 * 1024 * 1024


def _raw(value):
    return json.dumps(
        asdict(value), sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


@dataclass(frozen=True, slots=True)
class RetentionArchiveIndex:
    size_bytes: int
    digest: str
    part_digests: tuple[str, ...]

    def __post_init__(self):
        if (
            type(self.size_bytes) is not int
            or not 1 <= self.size_bytes <= _MAX_REVIEW_BYTES
            or type(self.part_digests) is not tuple
            or len(self.part_digests)
            != (self.size_bytes + _REVIEW_PART_BYTES - 1) // _REVIEW_PART_BYTES
        ):
            raise CoreStorageUnavailable("Retained review artifact is incomplete.")
        for value in (self.digest, *self.part_digests):
            if (
                type(value) is not str
                or len(value) != 64
                or any(c not in "0123456789abcdef" for c in value)
            ):
                raise CoreStorageUnavailable("Retained review artifact digest is invalid.")


def write_retention(directory: Path, retention) -> RetentionArchiveIndex:
    raw = retention.to_bytes()
    if len(raw) > _MAX_REVIEW_BYTES:
        raise CoreStorageUnavailable("Retained review exceeds its supported byte limit.")
    digests = []
    with private_archive_directory(directory) as descriptor:
        for index, start in enumerate(range(0, len(raw), _REVIEW_PART_BYTES)):
            name, part = f"review-{index:06}.part", raw[start : start + _REVIEW_PART_BYTES]
            if _read_bytes(descriptor, name, max_bytes=65536) is not None:
                raise CoreStorageUnavailable("Retained review artifact already exists.")
            _publish_bytes(descriptor, name, part, max_bytes=65536)
            digests.append(hashlib.sha256(part).hexdigest())
    return RetentionArchiveIndex(len(raw), hashlib.sha256(raw).hexdigest(), tuple(digests))


def read_retention(directory: Path, index: RetentionArchiveIndex):
    parts = []
    with private_archive_directory(directory) as descriptor:
        for number, digest in enumerate(index.part_digests):
            part = _read_bytes(descriptor, f"review-{number:06}.part", max_bytes=65536)
            if (
                part is None
                or len(part) > _REVIEW_PART_BYTES
                or hashlib.sha256(part).hexdigest() != digest
            ):
                raise CoreStorageUnavailable(
                    "Retained review part differs from its fixed manifest."
                )
            parts.append(part)
    raw = b"".join(parts)
    if len(raw) != index.size_bytes or hashlib.sha256(raw).hexdigest() != index.digest:
        raise CoreStorageUnavailable("Retained review set is incomplete.")
    return CoreRestoreRetention.from_payload(_payload(raw))


@dataclass(frozen=True, slots=True)
class CoreBackupManifest:
    backup_id: str
    revision: CoreStorageRevision
    fingerprint: CoreStorageFingerprint
    archive_digest: str
    tool_version: str
    objects: ObjectArchiveManifest
    retention: RetentionArchiveIndex
    schema: int = 2
    configuration: ConfigurationArchive | None = None

    def __post_init__(self):
        try:
            if type(self.backup_id) is not str or str(UUID(self.backup_id)) != self.backup_id:
                raise ValueError
        except ValueError, TypeError, AttributeError:
            raise CoreStorageUnavailable("Backup identity is invalid.") from None
        if (
            type(self.schema) is not int
            or self.schema != 2
            or self.configuration is not None
            and type(self.configuration) is not ConfigurationArchive
            or type(self.revision) is not CoreStorageRevision
            or type(self.fingerprint) is not CoreStorageFingerprint
            or type(self.objects) is not ObjectArchiveManifest
            or type(self.retention) is not RetentionArchiveIndex
            or self.revision.identity != self.fingerprint.history.identity
            or type(self.tool_version) is not str
            or not 1 <= len(self.tool_version) <= 128
            or any(not 32 <= ord(character) < 127 for character in self.tool_version)
        ):
            raise CoreStorageUnavailable(
                "Backup manifest is outside its supported storage profile."
            )
        self.receipt()

    def to_bytes(self):
        raw = _raw(self)
        if len(raw) > _MAX_MANIFEST_BYTES:
            raise BackupCapacityExceeded("Backup manifest exceeds its supported metadata size.")
        return raw

    def receipt(self):
        return RetainedCoreBackup(
            self.backup_id,
            self.fingerprint.history,
            hashlib.sha256(_raw(self)).hexdigest(),
            self.archive_digest,
            self.fingerprint.digest,
        )

    @classmethod
    def from_bytes(cls, raw):
        if type(raw) is not bytes or len(raw) > _MAX_MANIFEST_BYTES:
            raise CoreStorageUnavailable("Backup manifest is invalid or too large.")
        try:
            value = _payload(raw)
            revision, fingerprint = value["revision"], value["fingerprint"]
            return cls(
                **{
                    **value,
                    "configuration": (
                        None
                        if value["configuration"] is None
                        else ConfigurationArchive(**value["configuration"])
                    ),
                    "revision": CoreStorageRevision(
                        **{**revision, "identity": CoreStoreIdentity(**revision["identity"])}
                    ),
                    "fingerprint": CoreStorageFingerprint(
                        **{
                            **fingerprint,
                            "history": _admission(fingerprint["history"]),
                            "table_counts": tuple(map(tuple, fingerprint["table_counts"])),
                        }
                    ),
                    "objects": ObjectArchiveManifest.from_payload(value["objects"]),
                    "retention": RetentionArchiveIndex(
                        **{
                            **value["retention"],
                            "part_digests": tuple(value["retention"]["part_digests"]),
                        }
                    ),
                }
            )
        except KeyError, TypeError, ValueError:
            raise CoreStorageUnavailable("Backup manifest is invalid.") from None


def publish_manifest(directory: Path, manifest: CoreBackupManifest):
    with private_archive_directory(directory) as descriptor:
        if _read_bytes(descriptor, _MANIFEST, max_bytes=_MAX_MANIFEST_BYTES) is not None:
            raise CoreStorageUnavailable("Backup manifest has already been published.")
        _publish_bytes(descriptor, _MANIFEST, manifest.to_bytes(), max_bytes=_MAX_MANIFEST_BYTES)


def read_manifest(directory: Path, *, retained: RetainedCoreBackup):
    with private_archive_directory(directory) as descriptor:
        raw = _read_bytes(descriptor, _MANIFEST, max_bytes=_MAX_MANIFEST_BYTES)
    if raw is None or hashlib.sha256(raw).hexdigest() != retained.manifest_digest:
        raise CoreStorageUnavailable(
            "Backup manifest lacks exact independently retained provenance."
        )
    manifest = CoreBackupManifest.from_bytes(raw)
    if manifest.receipt() != retained:
        raise CoreStorageUnavailable("Backup manifest differs from retained deployment custody.")
    return manifest


def inspect_retained_manifest(directory: Path, lease) -> CoreBackupManifest | None:
    """Return retained provenance, or its absence; malformed or changed proof still fails.

    Absence does not classify an earlier native capture as failed or authorize
    reuse of its files. Only a separately authorized capture may use a new path.
    """
    with private_archive_directory(directory) as descriptor:
        raw = _read_bytes(descriptor, _MANIFEST, max_bytes=_MAX_MANIFEST_BYTES)
    if raw is None:
        return None
    candidate = CoreBackupManifest.from_bytes(raw)
    receipt = lease.retained_backup(candidate.backup_id)
    if receipt is None:
        return None
    return read_manifest(directory, retained=receipt)


def read_retained_manifest(directory: Path, lease):
    """The archive may name an index key; only independent anchor custody grants provenance."""
    manifest = inspect_retained_manifest(directory, lease)
    if manifest is None:
        raise CoreStorageUnavailable("Backup has no independently retained provenance.")
    return manifest


def validate_archive_destination(directory, home, anchor):
    """Reject a known unusable destination before an installed service is paused."""
    if (
        not directory.is_absolute()
        or directory in (home, anchor)
        or directory.is_relative_to(home)
        or home.is_relative_to(directory)
        or directory.is_relative_to(anchor)
        or anchor.is_relative_to(directory)
        or directory.parent.resolve(strict=True) != directory.parent
    ):
        raise CoreStorageUnavailable(
            "Backup archive must be a separate absolute private directory."
        )
    try:
        directory.lstat()
    except FileNotFoundError:
        return
    raise CoreStorageUnavailable("Backup requires a new archive directory.")


def create_archive_directory(directory, home, anchor):
    # Recheck under maintenance; creation itself remains exclusive against races.
    validate_archive_destination(directory, home, anchor)
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import create_private_directory

        create_private_directory(directory)
        return
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        raise CoreStorageUnavailable("Backup requires a new archive directory.") from None
    with private_archive_directory(directory) as descriptor:
        os.fsync(descriptor)
    parent = os.open(directory.parent, os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def prepare_backup_manifest(
    *, home, revision, history, captured, directory, boundary=None, configuration=None
):
    from branespace.kernel.ports.substrate.namespace import CapturedCoreBackup

    if type(captured) is not CapturedCoreBackup:
        raise CoreStorageUnavailable("Storage capture did not return its declared contract.")
    fingerprint, retention = captured.fingerprint, captured.retention
    expected_boundary = boundary or (
        fingerprint.history.history_id,
        fingerprint.event_id,
        fingerprint.event_sequence,
    )
    if (
        fingerprint.history != history
        or retention.history != fingerprint.history
        or (retention.head_event_id, retention.head_sequence)
        != (fingerprint.event_id, fingerprint.event_sequence)
        or (retention.backup_history_id, retention.backup_event_id, retention.backup_event_sequence)
        != expected_boundary
    ):
        raise CoreStorageUnavailable("Storage capture differs from its exact history boundary.")
    exclusions = tuple(item.deletion.conversation_id for item in retention.exclusions)
    objects = capture_objects(
        home, directory, captured.object_roster, excluded_resources=exclusions
    )
    manifest = CoreBackupManifest(
        str(uuid4()),
        revision,
        fingerprint,
        captured.archive_digest,
        captured.tool_version,
        objects,
        write_retention(directory, retention),
        configuration=configuration,
    )
    return manifest, retention
