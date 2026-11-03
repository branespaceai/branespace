"""Coherent storage consumed by plugin lifecycle and operational settings."""

from collections.abc import Iterator
from contextlib import AbstractContextManager
from typing import Protocol

from branespace.kernel.domain.extensions.plugin_settings import PluginSettingsSnapshot
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.extensions.plugin_registry_sources import PluginRegistrySourceStore
from branespace.kernel.ports.extensions.plugin_settings import (
    PluginSettingsSchemaActivationResolver,
    PluginSettingsSchemaCurrentReader,
    PluginSettingsStore,
)
from branespace.kernel.ports.extensions.plugins import (
    PluginLifecycleStore,
    PluginRuntimeCatalogFacts,
)
from branespace.kernel.ports.extensions.preparation_changes import (
    ProfilePreparationChangeQuery,
    ProfilePreparationChangeReader,
)
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.settings import SettingsStore
from branespace.kernel.ports.substrate.storage import CoreHistoryReader
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


class PluginConfigurationStorageError(RuntimeError):
    """The selected plugin configuration store is unavailable or incompatible."""


class PluginConfigurationEvents(EventAppender, Protocol):
    def list_events_by_type(self, *, event_types: tuple[str, ...]) -> tuple[Event, ...]: ...


class PluginConfigurationSettings(PluginSettingsStore, Protocol):
    def history(self, *, plugin_id: str) -> Iterator[PluginSettingsSnapshot]: ...


class PluginConfigurationSession(ScopedTransactionManager, Protocol):
    history: CoreHistoryReader

    @property
    def admitted_history(self) -> CoreHistoryAdmission | None:
        """Exact caller-supplied pin, never discovered or renewed from database state.

        None retains the unenrolled-initial-history requirement. Consumers may use
        this pin as their default expectation; an explicitly retained pin still wins.
        """
        ...

    settings_registry: SettingsStore
    registry_sources: PluginRegistrySourceStore
    lifecycle: PluginLifecycleStore
    settings: PluginConfigurationSettings
    events: PluginConfigurationEvents
    preparation_changes: ProfilePreparationChangeQuery

    def require_participants(self, scope: TransactionScope) -> None: ...

    def read_snapshot(self) -> AbstractContextManager[None]: ...

    def settings_schema_reader(
        self, resolver: PluginSettingsSchemaActivationResolver
    ) -> PluginSettingsSchemaCurrentReader: ...


class PluginConfigurationProvider(Protocol):
    def runtime_catalog_facts(
        self, *, expected_history: CoreHistoryAdmission | None = None
    ) -> PluginRuntimeCatalogFacts: ...

    def preparation_reader(self) -> ProfilePreparationChangeReader: ...

    def session(
        self, *, readonly: bool = False
    ) -> AbstractContextManager[PluginConfigurationSession]: ...
