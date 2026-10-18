"""Non-secret storage boot inputs; no vault, history anchor or runtime registration."""

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.destination import read_destination
from branespace.bootstrap.storage.files import _publish_bytes, _read_bytes
from branespace.bootstrap.storage.history import _payload
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStorageUnavailable

from .backup_objects import private_archive_directory

_FILENAME = "configuration.json"
_MAX_BYTES = 65536


@dataclass(frozen=True, slots=True)
class ConfigurationArchive:
    digest: str
    size_bytes: int

    def __post_init__(self):
        if (
            type(self.digest) is not str
            or len(self.digest) != 64
            or any(c not in "0123456789abcdef" for c in self.digest)
            or type(self.size_bytes) is not int
            or not 1 <= self.size_bytes <= _MAX_BYTES
        ):
            raise CoreStorageUnavailable("Backup configuration identity is invalid.")


@dataclass(frozen=True, slots=True)
class CapturedConfiguration:
    binding: CoreStorageBinding
    destination: bytes | None

    def __post_init__(self):
        if type(self.binding) is not CoreStorageBinding:
            raise CoreStorageUnavailable("Backup storage binding is invalid.")
        if self.binding.destination_digest is None:
            if self.destination is not None:
                raise CoreStorageUnavailable("Local storage backup has unexpected coordinates.")
        elif (
            type(self.destination) is not bytes
            or not 0 < len(self.destination) <= 32768
            or hashlib.sha256(self.destination).hexdigest() != self.binding.destination_digest
        ):
            raise CoreStorageUnavailable("Backup destination differs from its selected binding.")

    def to_bytes(self):
        value = {
            "schema": 1,
            "storage_binding": self.binding.to_bytes().decode("ascii"),
            "destination_base64": (
                None if self.destination is None else base64.b64encode(self.destination).decode()
            ),
        }
        raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")
        if len(raw) > _MAX_BYTES:
            raise CoreStorageUnavailable("Backup boot metadata exceeds its supported bound.")
        return raw

    @classmethod
    def from_bytes(cls, raw):
        try:
            value = _payload(raw)
            if (
                set(value) != {"schema", "storage_binding", "destination_base64"}
                or type(value["schema"]) is not int
                or value["schema"] != 1
            ):
                raise ValueError
            result = cls(
                CoreStorageBinding.from_bytes(value["storage_binding"].encode("ascii")),
                None
                if value["destination_base64"] is None
                else base64.b64decode(value["destination_base64"], validate=True),
            )
            if result.to_bytes() != raw:
                raise ValueError
            return result
        except ValueError, TypeError, AttributeError, UnicodeError:
            raise CoreStorageUnavailable("Backup boot configuration is invalid.") from None


def current_configuration(home: Path, expected: CoreStorageBinding):
    binding = capture_settled_binding(home)
    if binding != expected:
        raise CoreStorageUnavailable("Selected storage changed during backup.")
    destination = (
        None
        if binding.destination_digest is None
        else read_destination(home, binding.destination_digest)
    )
    return CapturedConfiguration(binding, destination)


def capture_configuration(home: Path, directory: Path, expected: CoreStorageBinding):
    configuration = current_configuration(home, expected)
    raw = configuration.to_bytes()
    try:
        with private_archive_directory(directory) as descriptor:
            if _read_bytes(descriptor, _FILENAME, max_bytes=_MAX_BYTES) is not None:
                raise CoreStorageUnavailable("Backup configuration already exists.")
            _publish_bytes(descriptor, _FILENAME, raw, max_bytes=_MAX_BYTES)
    except OSError:
        raise CoreStorageUnavailable("Backup configuration custody is unavailable.") from None
    return ConfigurationArchive(hashlib.sha256(raw).hexdigest(), len(raw))


def verify_configuration(
    directory: Path, archive: ConfigurationArchive, revision: CoreStorageRevision
):
    if type(archive) is not ConfigurationArchive or type(revision) is not CoreStorageRevision:
        raise CoreStorageUnavailable("Backup configuration requires exact manifest custody.")
    try:
        with private_archive_directory(directory) as descriptor:
            raw = _read_bytes(descriptor, _FILENAME, max_bytes=_MAX_BYTES)
    except OSError:
        raise CoreStorageUnavailable("Backup configuration custody is unavailable.") from None
    if (
        raw is None
        or len(raw) != archive.size_bytes
        or hashlib.sha256(raw).hexdigest() != archive.digest
    ):
        raise CoreStorageUnavailable("Backup configuration differs from its manifest.")
    result = CapturedConfiguration.from_bytes(raw)
    if result.binding.admitted_revision != revision:
        raise CoreStorageUnavailable("Backup configuration belongs to another storage selection.")
    return result
