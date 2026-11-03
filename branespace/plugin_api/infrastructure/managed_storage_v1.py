"""Captured startup factory for an admitted managed Core storage profile.

This exposes lifecycle, maintenance and restoration ports, not package admission,
host bootstrap files or authority to restore a deployment. Factories validate
destinations and return ports without opening storage or resolving credentials.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from inspect import iscoroutinefunction

from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.namespace import (
    ManagedNamespace,
    ManagedStorageMaintenance,
    ManagedStorageRestoration,
)
from branespace.kernel.ports.substrate.storage import CoreStorageBootstrap
from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext


@dataclass(frozen=True, slots=True)
class ManagedCoreStorageContext(CoreStorageContext):
    history: CoreHistoryAdmission | None = None

    def __post_init__(self):
        if self.history is not None and (
            type(self.history) is not CoreHistoryAdmission
            or self.history.identity != self.revision.identity
        ):
            raise CoreStorageUnavailable("Managed storage history belongs to another selection.")


@dataclass(frozen=True, slots=True)
class ManagedCoreStorageServices:
    """One retained factory result with the same mandatory closure as personal Core.

    The host settles runtime and operator consumers before closing this owner.
    Exact API digest admission rejects packages predating this lifecycle field.
    """

    bootstrap: CoreStorageBootstrap
    runtime: ConversationStorageProvider
    operator: ConversationStorageProvider
    namespace: ManagedNamespace
    maintenance: ManagedStorageMaintenance
    restoration: ManagedStorageRestoration
    probe_initialization: Callable[[], None]
    location: str
    close: Callable[[], None] = field(repr=False, compare=False)

    def __post_init__(self):
        if (
            not callable(self.close)
            or iscoroutinefunction(self.close)
            or iscoroutinefunction(type(self.close).__call__)
        ):
            raise CoreStorageUnavailable("Managed storage lifecycle is unavailable.")


ManagedCoreStorageFactory = Callable[[ManagedCoreStorageContext], ManagedCoreStorageServices]

__all__ = (
    "ManagedCoreStorageContext",
    "ManagedCoreStorageFactory",
    "ManagedCoreStorageServices",
)
