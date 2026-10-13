"""Pin personal Core storage once for a complete source operation."""

from pathlib import Path

from branespace.app.services.extensions.management.persistence.storage import (
    plugin_configuration_storage,
)
from branespace.kernel.domain.extensions.registry_sources import PluginRegistrySourceRecord
from branespace.kernel.ports.extensions.configuration import PluginConfigurationProvider


def source_storage(
    home: Path | None, provider: PluginConfigurationProvider | None
) -> PluginConfigurationProvider:
    return plugin_configuration_storage(home, provider)


def read_source(
    provider: PluginConfigurationProvider, source_id: str
) -> PluginRegistrySourceRecord | None:
    with provider.session(readonly=True) as session, session.read_snapshot():
        return session.registry_sources.get(source_id)


def read_sources(provider: PluginConfigurationProvider, *, limit: int):
    with provider.session(readonly=True) as session, session.read_snapshot():
        return session.registry_sources.list_records(
            limit=limit, after_source_id=None, include_deleted=False
        )
