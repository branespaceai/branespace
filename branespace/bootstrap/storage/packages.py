"""Private native admission pins; no executable paths or feature lifecycle state."""

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from branespace.bootstrap.storage.files import _directory, _publish_bytes, _read_bytes
from branespace.bootstrap.storage.runtime import require_storage_maintenance
from branespace.kernel.domain.extensions.runtime_artifacts import (
    validate_runtime_artifact_plugin_id,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

PACKAGE_PINS_FILENAME = "core-storage.packages.json"
_SCHEMA = "branespace.storage-package-admissions.v2"
_MAX_BYTES = 16384


@dataclass(frozen=True, slots=True)
class StoragePackagePin:
    provider_id: str
    artifact_digest: str
    engine: str
    destination_kind: str
    destination: str
    profile: str = "personal-core.v1"

    def __post_init__(self):
        try:
            validate_runtime_artifact_plugin_id(self.provider_id)
        except ValueError, TypeError:
            raise CoreStorageUnavailable("Storage package identity is invalid.") from None
        if self.profile not in ("personal-core.v1", "managed-core.model-only.v1"):
            raise CoreStorageUnavailable("Storage package profile is unsupported.")
        if self.profile == "managed-core.model-only.v1" and self.destination_kind != "coordinates":
            raise CoreStorageUnavailable("Managed storage requires destination coordinates.")
        for value in (self.provider_id, self.engine):
            if type(value) is not str or re.fullmatch(r"[a-z0-9_.-]{1,128}", value) is None:
                raise CoreStorageUnavailable("Storage package identity is invalid.")
        if self.provider_id.startswith("branespace."):
            raise CoreStorageUnavailable("Storage package uses a reserved host identity.")
        if (
            type(self.artifact_digest) is not str
            or re.fullmatch(r"[0-9a-f]{64}", self.artifact_digest) is None
        ):
            raise CoreStorageUnavailable("Storage package digest is invalid.")
        if self.destination_kind == "coordinates":
            if self.destination != "config/core-storage.destination.json":
                raise CoreStorageUnavailable("Storage package destination is invalid.")
        elif self.destination_kind == "local-path":
            if (
                type(self.destination) is not str
                or re.fullmatch(r"data/[a-zA-Z0-9_.-]{1,128}", self.destination) is None
                or self.destination in {"data/.", "data/.."}
            ):
                raise CoreStorageUnavailable("Storage package destination is invalid.")
        else:
            raise CoreStorageUnavailable("Storage package destination kind is invalid.")

    @property
    def identity(self):
        return self.provider_id, self.profile, self.engine, self.destination_kind, self.destination


def _encode(pins):
    return (
        json.dumps(
            {"schema": _SCHEMA, "providers": [asdict(pins[key]) for key in sorted(pins)]},
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode()


def _read(directory):
    raw = _read_bytes(directory, PACKAGE_PINS_FILENAME, max_bytes=_MAX_BYTES)
    if raw is None:
        return {}
    try:
        value = json.loads(raw)
        if set(value) != {"schema", "providers"} or value["schema"] != _SCHEMA:
            raise ValueError
        if type(value["providers"]) is not list or len(value["providers"]) > 16:
            raise ValueError
        records = tuple(StoragePackagePin(**row) for row in value["providers"])
        pins = {record.provider_id: record for record in records}
        if len(pins) != len(records) or _encode(pins) != raw:
            raise ValueError
        return pins
    except (ValueError, TypeError, UnicodeError, AttributeError) as exc:
        raise CoreStorageUnavailable("Storage package admissions are malformed.") from exc


def read_package_pin(home: Path, provider_id: str) -> StoragePackagePin:
    with _directory(home) as directory:
        pin = _read(directory).get(provider_id)
    if pin is None:
        raise CoreStorageUnavailable("Requested storage package has not been admitted.")
    return pin


def list_package_pins(home: Path) -> tuple[StoragePackagePin, ...]:
    # Native setup can inspect an empty admission inventory before its first
    # custody record or database exists, just as read_setup_custody can.
    with _directory(home, create_lock=True) as directory:
        pins = _read(directory)
    return tuple(pins[key] for key in sorted(pins))


def publish_package_pin(home: Path, pin: StoragePackagePin, *, custody) -> None:
    require_storage_maintenance(custody, home)
    with _directory(home, create_lock=True) as directory:
        pins = _read(directory)
        previous = pins.get(pin.provider_id)
        if previous is not None and previous.identity != pin.identity:
            raise CoreStorageUnavailable(
                "An admitted provider cannot change its profile or destination contract."
            )
        if previous is None and len(pins) >= 16:
            raise CoreStorageUnavailable("Storage package admission capacity is exhausted.")
        pins[pin.provider_id] = pin
        _publish_bytes(directory, PACKAGE_PINS_FILENAME, _encode(pins), max_bytes=_MAX_BYTES)
