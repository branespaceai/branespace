"""Checks shared by native registry source projections."""

from branespace.kernel.domain.extensions.registry_sources import (
    PluginRegistrySourceRecord,
    PluginRegistrySourceStatus,
)
from branespace.kernel.ports.extensions.plugin_registry_sources import (
    PluginRegistrySourceProjectionError,
    PluginRegistrySourceStoreRevisionConflict,
)


def require_creation(record: PluginRegistrySourceRecord) -> None:
    if record.status is not PluginRegistrySourceStatus.ACTIVE:
        raise PluginRegistrySourceProjectionError("created registry source must be active.")
    if record.created_at != record.updated_at:
        raise PluginRegistrySourceProjectionError(
            "created registry source timestamps must be equal."
        )


def _active_projection(store, source_id: str, expected_revision: str) -> PluginRegistrySourceRecord:
    current = store._required_projection(source_id)
    if (
        current.status is not PluginRegistrySourceStatus.ACTIVE
        or current.revision != expected_revision
    ):
        raise PluginRegistrySourceStoreRevisionConflict(
            "registry source projection revision changed."
        )
    return current


def prior_for_replacement(
    store, record: PluginRegistrySourceRecord, expected_revision: str
) -> PluginRegistrySourceRecord:
    if record.status is not PluginRegistrySourceStatus.ACTIVE:
        raise PluginRegistrySourceProjectionError("replacement registry source must be active.")
    current = _active_projection(store, record.source_id, expected_revision)
    if (
        current.created_at != record.created_at
        or current.document.immutable_identity() != record.document.immutable_identity()
        or record.revision == expected_revision
        or record.updated_at < current.updated_at
    ):
        raise PluginRegistrySourceProjectionError(
            "registry source replacement changed immutable durable identity."
        )
    return current


def prior_for_tombstone(
    store, record: PluginRegistrySourceRecord, expected_revision: str
) -> PluginRegistrySourceRecord:
    if record.status is not PluginRegistrySourceStatus.DELETED:
        raise PluginRegistrySourceProjectionError("registry source tombstone is required.")
    current = _active_projection(store, record.source_id, expected_revision)
    if (
        current.document != record.document
        or current.created_at != record.created_at
        or record.revision == expected_revision
        or record.updated_at < current.updated_at
    ):
        raise PluginRegistrySourceProjectionError(
            "registry source tombstone changed its retained document."
        )
    return current
