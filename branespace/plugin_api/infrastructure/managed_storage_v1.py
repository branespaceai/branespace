"""Captured startup factory for an admitted managed Core storage profile.

This exposes lifecycle, maintenance and restoration ports, not package admission,
host bootstrap files or authority to restore a deployment. Factories validate
destinations and return ports without opening storage or resolving credentials.
"""

from branespace.kernel.ports.infrastructure.managed_storage import (
    ManagedCoreStorageContext,
    ManagedCoreStorageFactory,
    ManagedCoreStorageServices,
)

__all__ = (
    "ManagedCoreStorageContext",
    "ManagedCoreStorageFactory",
    "ManagedCoreStorageServices",
)
