"""Content-free selected-storage maintenance inspection; never update authority.

The admitted candidate adapter reads canonical admission and migration receipts
in one database snapshot. Only the trusted adapter release declares reviewed
forward migrations, pinned to their complete identities and checksums. A scope
does not prove DDL privileges, backup readiness or permission to run the work.
"""

from branespace.kernel.ports.infrastructure.maintenance import (
    CoreStorageMaintenanceScope,
    CoreStorageMigration,
    require_maintenance_transition,
)

__all__ = (
    "require_maintenance_transition",
    "CoreStorageMigration",
    "CoreStorageMaintenanceScope",
)
