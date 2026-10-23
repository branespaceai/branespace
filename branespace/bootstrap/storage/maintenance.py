"""One bounded recoverable provider-change intent, never a fallback selection."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.files import (
    CURRENT_FILENAME,
    _directory,
    _publish_bytes,
    _read,
    _read_bindings,
    _read_bytes,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable, CoreStoreIdentity

MAINTENANCE_FILENAME = "core-storage.maintenance.json"


@dataclass(frozen=True, slots=True)
class CoreStorageMaintenance:
    before: CoreStorageBinding
    after: CoreStorageBinding
    migration_digest: str
    schema: str = "branespace.core_storage_maintenance.v1"

    def __post_init__(self):
        if (
            self.schema != "branespace.core_storage_maintenance.v1"
            or type(self.before) is not CoreStorageBinding
            or type(self.after) is not CoreStorageBinding
            or self.before.initial_binding != self.after.initial_binding
            or self.after.selection_revision != self.before.selection_revision + 1
            or self.after.artifact_digest == self.before.artifact_digest
        ):
            raise CoreStorageUnavailable("Core storage maintenance intent is inconsistent.")
        CoreStoreIdentity(
            self.before.store_id,
            self.before.history_id,
            self.before.initialization_id,
            self.migration_digest,
        )

    def to_bytes(self) -> bytes:
        return (json.dumps(asdict(self), sort_keys=True, separators=(",", ":")) + "\n").encode()

    @classmethod
    def from_bytes(cls, raw: bytes):
        try:
            value = json.loads(raw)
            if set(value) != {"before", "after", "migration_digest", "schema"}:
                raise ValueError
            value["before"] = CoreStorageBinding(**value["before"])
            value["after"] = CoreStorageBinding(**value["after"])
            result = cls(**value)
            if result.to_bytes() != raw:
                raise ValueError
            return result
        except (ValueError, TypeError, UnicodeError) as exc:
            raise CoreStorageUnavailable("Core storage maintenance intent is malformed.") from exc


def _read_intent(directory: int) -> CoreStorageMaintenance | None:
    raw = _read_bytes(directory, MAINTENANCE_FILENAME)
    return None if raw is None else CoreStorageMaintenance.from_bytes(raw)


def read_maintenance(home: Path) -> CoreStorageMaintenance | None:
    with _directory(home) as directory:
        return _read_intent(directory)


def require_settled_maintenance(home: Path, current: CoreStorageBinding) -> None:
    intent = read_maintenance(home)
    if intent is not None and intent.after != current:
        raise CoreStorageUnavailable(
            "Core storage maintenance is incomplete; resume it explicitly."
        )


def capture_settled_binding(home: Path, *, wait: bool = False) -> CoreStorageBinding:
    """Read settled selection; optional reporters skip contention by default.

    Authoritative lifecycle checks may use the binding lock's bounded wait.
    Waiting does not relax selection or unfinished-maintenance validation.
    """
    current, intent = capture_maintenance_state(home, wait=wait)
    if intent is not None and intent.after != current:
        raise CoreStorageUnavailable("Optional reporting storage is not settled.")
    return current


def capture_maintenance_state(
    home: Path, *, wait: bool = False
) -> tuple[CoreStorageBinding, CoreStorageMaintenance | None]:
    """Read the closed boot binding and maintenance intent under one file lock.

    An unfinished intent is evidence for explicit repair, never runtime admission.
    """
    with _directory(home, wait=wait) as directory:
        _, current = _read_bindings(directory)
        intent = _read_intent(directory)
        if current is None:
            raise CoreStorageUnavailable("Optional reporting storage is not settled.")
        return current, intent


def stage_maintenance(home: Path, intent: CoreStorageMaintenance) -> None:
    with _directory(home) as directory:
        current = _read(directory, CURRENT_FILENAME)
        previous = _read_intent(directory)
        if previous == intent and current in (intent.before, intent.after):
            return
        if current != intent.before or (previous is not None and previous.after != current):
            raise CoreStorageUnavailable("Core storage maintenance has another unresolved intent.")
        _publish_bytes(directory, MAINTENANCE_FILENAME, intent.to_bytes())


def publish_maintained_binding(home: Path, intent: CoreStorageMaintenance) -> None:
    """Caller has proved the exact canonical provider receipt under runtime exclusion."""
    with _directory(home) as directory:
        if _read_intent(directory) != intent:
            raise CoreStorageUnavailable("Core storage maintenance intent changed.")
        current = _read(directory, CURRENT_FILENAME)
        if current == intent.after:
            return
        if current != intent.before:
            raise CoreStorageUnavailable("Core storage selection changed during maintenance.")
        _publish_bytes(directory, CURRENT_FILENAME, intent.after.to_bytes())
