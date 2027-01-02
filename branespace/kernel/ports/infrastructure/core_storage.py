"""ADR-175 factory contract for one admitted personal Core storage implementation.

The host verifies the artifact and captures its selection before calling a
factory. Constructing these values grants no admission or maintenance authority.
Factories return ports without opening or initializing storage. Individual port
operations retain the exact revision and the adapter's transaction guarantees.
The pre-release Python API is admitted by its exact API digest. Mandatory
lifecycle additions change that digest; a package with the old digest cannot
load under the new host, even though immutable storage contract IDs stay fixed.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from inspect import iscoroutinefunction
from pathlib import Path
from typing import Protocol

from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.extensions.configuration import PluginConfigurationProvider
from branespace.kernel.ports.extensions.record_fields import RecordSchemaMaintenance
from branespace.kernel.ports.governance.browser_bindings import LocalShellBrowserBindingStore
from branespace.kernel.ports.infrastructure.backup import (
    PersonalCoreStorageBackup,
    PersonalCoreStorageRestoration,
)
from branespace.kernel.ports.infrastructure.maintenance import CoreStorageMaintenanceScope
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorLayoutProvisioner
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutProvisioner
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.kernel.ports.substrate.storage import CoreStorageBootstrap

CORE_STORAGE_CONTRACT = "branespace.core-storage.v1"


class StorageSetupProbeFailure(CoreStorageUnavailable):
    """A known prerequisite failure with no native error or destination details.

    Personal and managed setup probes may report only these closed facts. The
    host revalidates the code before projection; arbitrary exceptions stay hidden.
    This diagnostic grants no initialization, credential or recovery authority.
    """

    CODES = frozenset(
        {
            "operator_permissions_required",
            "runtime_permissions_required",
            "runtime_permissions_excessive",
            "namespace_not_empty",
            "postgresql_version_unsupported",
            "oracle_version_unsupported",
            "sqlserver_version_unsupported",
            "sqlserver_snapshot_isolation_required",
        }
    )

    def __init__(self, code: str):
        if type(code) is not str or code not in self.CODES:
            raise CoreStorageUnavailable("Storage setup probe diagnostic is invalid.")
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class StorageSetupNativeIndexFact:
    """Optional configuration observation, never storage or execution authority.

    Release only after the explicit setup probe and its resource cleanup finish.
    Absence means unreported; a ready fact does not promise a future index build.
    Guidance is an adapter-owned closed identifier, never native error prose.
    """

    state: str
    guidance: str = "oracle_vector_pool"

    def __post_init__(self):
        if (
            type(self.state) is not str
            or self.state not in {"ready", "configuration_required", "unavailable"}
            or type(self.guidance) is not str
            or self.guidance != "oracle_vector_pool"
        ):
            raise CoreStorageUnavailable("Storage setup native-index fact is invalid.")

    def to_payload(self):
        self.__post_init__()
        return {"state": self.state, "guidance": self.guidance}


class CoreStorageCredentials(Protocol):
    """Read a provisioned reference; ownership and vault mutation remain with the host."""

    def read_secret(self, secret_ref: SecretRef) -> SecretValue: ...


@dataclass(frozen=True, slots=True)
class CoreStorageContext:
    """One captured selection: absolute local path or canonical non-secret coordinates.

    The adapter validates its own destination format. It must not discover or read
    host selection files. Credential values are resolved only for the operation
    requiring them; merely constructing runtime services must not read credentials.
    """

    revision: CoreStorageRevision
    destination: Path | bytes = field(repr=False)
    credentials: CoreStorageCredentials = field(repr=False)
    history: CoreHistoryAdmission | None = None

    def __post_init__(self):
        if self.history is not None and (
            type(self.history) is not CoreHistoryAdmission
            or self.history.identity != self.revision.identity
        ):
            raise CoreStorageUnavailable("Core storage history belongs to another selection.")


@dataclass(frozen=True, slots=True)
class CoreStorageServices:
    """One selected owner, including the lifetime of all ordinary storage facets.

    ``close`` fences new leases and closes owned resources after consumers have
    settled. It is idempotent only after successful closure; active leases or
    failed cleanup remain failures. Closure must work after authority/history
    withdrawal and must not resolve credentials for an unused owner. Returning
    a facet does not transfer closure authority to its feature consumer.
    """

    bootstrap: CoreStorageBootstrap
    conversations: ConversationStorageProvider
    configuration: PluginConfigurationProvider
    statistics: NativeStatsRepository
    browser_bindings: LocalShellBrowserBindingStore
    probe_initialization: Callable[[], StorageSetupNativeIndexFact | None]
    require_revision: Callable[[], None]
    migration_digest: Callable[[], str]
    require_maintenance_target: Callable[[], None]
    maintain: Callable[[CoreStorageRevision, CoreStorageRevision, str], int]
    location: str
    close: Callable[[], None] = field(repr=False, compare=False)
    record_schemas: RecordSchemaMaintenance | None = None
    native_vector_layouts: NativeVectorLayoutProvisioner | None = None
    memory_native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None
    inspect_maintenance: (
        Callable[[CoreStorageRevision, CoreStorageRevision], CoreStorageMaintenanceScope] | None
    ) = None
    backup: PersonalCoreStorageBackup | None = None
    restoration: PersonalCoreStorageRestoration | None = None
    # Read-only candidate inspection returns capture for the exact prior revision
    # only when its schema and forward recovery route are declared by this adapter.
    # The host must retain exclusive maintenance throughout enrollment/capture;
    # this factory cannot admit the candidate, perform DDL or restore anything.
    backup_for_update: Callable[[CoreStorageMaintenanceScope], PersonalCoreStorageBackup] | None = (
        None
    )

    def __post_init__(self):
        if (
            not callable(self.close)
            or iscoroutinefunction(self.close)
            or iscoroutinefunction(type(self.close).__call__)
        ):
            raise CoreStorageUnavailable("Core storage lifecycle is unavailable.")


CoreStorageFactory = Callable[[CoreStorageContext], CoreStorageServices]

__all__ = (
    "CORE_STORAGE_CONTRACT",
    "CoreStorageContext",
    "CoreStorageCredentials",
    "CoreStorageFactory",
    "CoreStorageServices",
    "StorageSetupProbeFailure",
    "StorageSetupNativeIndexFact",
)
