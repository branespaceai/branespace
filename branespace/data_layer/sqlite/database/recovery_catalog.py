"""Trusted SQLite forward-recovery catalogs; archives never supply executable SQL."""

from dataclasses import dataclass

from branespace.data_layer.sqlite.database.manager import Migration, load_migrations
from branespace.data_layer.sqlite.runtime.provider_selection import migration_manifest_digest
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration

# A release adds an exact identity only after its native recovery transformation
# has been reviewed and demonstrated. No historical migration is adopted merely
# because it is a prefix, and normal-update approval alone is not recovery proof.
APPROVED_FORWARD_RECOVERY_MIGRATIONS: tuple[CoreStorageMigration, ...] = ()


@dataclass(frozen=True, slots=True)
class SQLiteRecoveryCatalog:
    source: tuple[Migration, ...]
    target: tuple[Migration, ...]
    transformations: tuple[CoreStorageMigration, ...]

    @property
    def source_digest(self):
        return migration_manifest_digest(self.source)

    @property
    def target_digest(self):
        return migration_manifest_digest(self.target)


def forward_recovery_catalog(source_digest):
    """Resolve only an exact shipped prefix with an entirely declared forward tail."""
    target = load_migrations()
    identities = tuple(
        CoreStorageMigration(item.version, item.name, item.checksum) for item in target
    )
    approved = APPROVED_FORWARD_RECOVERY_MIGRATIONS
    allowed = frozenset(approved)
    if tuple(item for item in identities if item in allowed) != approved:
        raise CoreStorageUnavailable(
            "SQLite recovery declarations differ from the trusted catalog."
        )
    for count in range(len(target) - 1, 0, -1):
        if identities[count] not in allowed:
            break
        source = target[:count]
        if migration_manifest_digest(source) == source_digest:
            return SQLiteRecoveryCatalog(source, target, identities[count:])
    raise CoreStorageUnavailable("SQLite backup has no declared forward schema recovery route.")
