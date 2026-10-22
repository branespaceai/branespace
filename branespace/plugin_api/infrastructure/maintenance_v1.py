"""Content-free selected-storage maintenance inspection; never update authority.

The admitted candidate adapter reads canonical admission and migration receipts
in one database snapshot. Only the trusted adapter release declares reviewed
forward migrations, pinned to their complete identities and checksums. A scope
does not prove DDL privileges, backup readiness or permission to run the work.
"""

import hashlib
import json
import re
from dataclasses import dataclass

from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStorageUnavailable


def require_maintenance_transition(before: CoreStorageRevision, after: CoreStorageRevision) -> None:
    if (
        type(before) is not CoreStorageRevision
        or type(after) is not CoreStorageRevision
        or before.identity != after.identity
        or after.revision != before.revision + 1
        or before.artifact_digest == after.artifact_digest
        or before.binding_digest == after.binding_digest
    ):
        raise CoreStorageUnavailable(
            "Storage update requires an exact forward artifact transition."
        )


@dataclass(frozen=True, slots=True)
class CoreStorageMigration:
    version: str
    name: str
    checksum: str

    def __post_init__(self):
        if (
            type(self.version) is not str
            or re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", self.version) is None
            or type(self.name) is not str
            or re.fullmatch(r"[A-Za-z0-9_./-]{1,256}", self.name) is None
            or type(self.checksum) is not str
            or re.fullmatch(r"[a-f0-9]{64}", self.checksum) is None
        ):
            raise CoreStorageUnavailable("Storage migration identity is invalid.")


@dataclass(frozen=True, slots=True)
class CoreStorageMaintenanceScope:
    before: CoreStorageRevision
    after: CoreStorageRevision
    migrations: tuple[CoreStorageMigration, ...]
    applied_count: int
    approved_forward_migrations: tuple[CoreStorageMigration, ...] = ()

    def __post_init__(self):
        require_maintenance_transition(self.before, self.after)
        if (
            type(self.migrations) is not tuple
            or not 1 <= len(self.migrations) <= 16384
            or any(type(item) is not CoreStorageMigration for item in self.migrations)
            or type(self.applied_count) is not int
            or not 1 <= self.applied_count <= len(self.migrations)
            or len({item.version for item in self.migrations}) != len(self.migrations)
        ):
            raise CoreStorageUnavailable("Storage maintenance scope is invalid.")
        approved = self.approved_forward_migrations
        if (
            type(approved) is not tuple
            or len(approved) > len(self.migrations)
            or any(type(item) is not CoreStorageMigration for item in approved)
        ):
            raise CoreStorageUnavailable(
                "Storage forward-migration review differs from its catalog."
            )
        approved_set = frozenset(approved)
        if tuple(item for item in self.migrations if item in approved_set) != approved:
            raise CoreStorageUnavailable(
                "Storage forward-migration review differs from its catalog."
            )

    @property
    def migration_digest(self) -> str:
        values = [(item.version, item.name, item.checksum) for item in self.migrations]
        return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()

    @property
    def applied_migration_digest(self) -> str:
        """Exact already-applied catalog, distinct from the candidate's complete catalog."""
        values = [
            (item.version, item.name, item.checksum)
            for item in self.migrations[: self.applied_count]
        ]
        return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()

    @property
    def pending(self) -> tuple[CoreStorageMigration, ...]:
        return self.migrations[self.applied_count :]

    @property
    def unreviewed_forward_migrations(self) -> tuple[CoreStorageMigration, ...]:
        approved = frozenset(self.approved_forward_migrations)
        return tuple(item for item in self.pending if item not in approved)

    @property
    def database_backup_required(self) -> bool:
        """Schema changes need a verified pre-update database recovery point."""
        return bool(self.pending)

    def require_compatible_forward(self) -> None:
        """Compatibility alone grants neither maintenance nor backup authority."""
        if self.unreviewed_forward_migrations:
            raise CoreStorageUnavailable(
                "Selected storage has unreviewed forward migrations; normal update requires recovery review."
            )
