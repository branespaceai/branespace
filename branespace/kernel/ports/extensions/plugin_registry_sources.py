from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.extensions.registry_sources import PluginRegistrySourceRecord


class PluginRegistrySourceProjectionError(RuntimeError):
    """Registry-source projection differs from its canonical durable facts."""


class PluginRegistrySourceReadError(RuntimeError):
    """Registry-source persistence could not be read safely."""


class PluginRegistrySourceStoreConflict(RuntimeError):
    """Base error for a projection write rejected by current durable state."""


class PluginRegistrySourceStoreRevisionConflict(PluginRegistrySourceStoreConflict):
    pass


class PluginRegistrySourceStoreUniquenessConflict(PluginRegistrySourceStoreConflict):
    pass


class PluginRegistrySourceStore(Protocol):
    def create(self, *, record: PluginRegistrySourceRecord) -> PluginRegistrySourceRecord: ...

    def replace(
        self,
        *,
        record: PluginRegistrySourceRecord,
        expected_revision: str,
    ) -> PluginRegistrySourceRecord: ...

    def mark_deleted(
        self,
        *,
        record: PluginRegistrySourceRecord,
        expected_revision: str,
    ) -> PluginRegistrySourceRecord: ...

    def get(self, source_id: str) -> PluginRegistrySourceRecord | None: ...

    def list_records(
        self,
        *,
        limit: int,
        after_source_id: str | None,
        include_deleted: bool,
    ) -> tuple[PluginRegistrySourceRecord, ...]: ...
