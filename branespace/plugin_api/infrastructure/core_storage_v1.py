"""ADR-175 factory contract for one admitted personal Core storage implementation.

The host verifies the artifact and captures its selection before calling a
factory. Constructing these values grants no admission or maintenance authority.
Factories return ports without opening or initializing storage. Individual port
operations retain the exact revision and the adapter's transaction guarantees.
The pre-release Python API is admitted by its exact API digest. Mandatory
lifecycle additions change that digest; a package with the old digest cannot
load under the new host, even though immutable storage contract IDs stay fixed.
"""

from branespace.kernel.ports.infrastructure.core_storage import (
    CORE_STORAGE_CONTRACT,
    CoreStorageContext,
    CoreStorageCredentials,
    CoreStorageFactory,
    CoreStorageServices,
    StorageSetupNativeIndexFact,
    StorageSetupProbeFailure,
)

__all__ = (
    "CORE_STORAGE_CONTRACT",
    "CoreStorageContext",
    "CoreStorageCredentials",
    "CoreStorageFactory",
    "CoreStorageServices",
    "StorageSetupProbeFailure",
    "StorageSetupNativeIndexFact",
)
