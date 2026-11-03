from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from branespace.app.services.extensions.management.settings import (
    PluginSettingsNotFoundError,
    PluginSettingsSnapshotResult,
    get_plugin_settings,
)
from branespace.app.services.extensions.management.settings.commands import (
    resolve_activated_plugin_settings_schema,
)
from branespace.kernel.domain.extensions.plugin_settings import PluginSettingsSchemaArtifact

from .provider_catalog import LOCAL_MEMORY_PLUGIN_ID

StandardMemorySettingsState = Literal["missing", "current", "stale"]


@dataclass(frozen=True, slots=True)
class StandardMemorySettingsCurrentness:
    state: StandardMemorySettingsState
    snapshot: PluginSettingsSnapshotResult | None


def build_standard_memory_settings(
    *,
    inference_provider_id: str,
    inference_model_id: str,
    embedding_provider_id: str,
    embedding_model_id: str,
) -> dict[str, object]:
    return {
        "retention_target": {
            "provider_id": inference_provider_id,
            "model_id": inference_model_id,
        },
        "embedding_target": {
            "provider_id": embedding_provider_id,
            "model_id": embedding_model_id,
        },
    }


def inspect_standard_memory_settings_currentness(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    storage_provider,
) -> StandardMemorySettingsCurrentness:
    try:
        snapshot = get_plugin_settings(
            home=home,
            plugin_id=LOCAL_MEMORY_PLUGIN_ID,
            storage_provider=storage_provider,
        ).snapshot
    except PluginSettingsNotFoundError:
        return StandardMemorySettingsCurrentness(state="missing", snapshot=None)

    schema = resolve_activated_plugin_settings_schema(
        home=home,
        plugin_source_roots=plugin_source_roots,
        plugin_id=LOCAL_MEMORY_PLUGIN_ID,
        storage_provider=storage_provider,
    )
    return project_standard_memory_settings_currentness(snapshot=snapshot, schema=schema)


def project_standard_memory_settings_currentness(
    *,
    snapshot: PluginSettingsSnapshotResult | None,
    schema: PluginSettingsSchemaArtifact | None,
) -> StandardMemorySettingsCurrentness:
    """Compare supplied settings with the exact activated schema, without database work."""
    if snapshot is None:
        return StandardMemorySettingsCurrentness(state="missing", snapshot=None)
    if schema is None:
        from branespace.app.services.extensions.management.settings.commands import (
            PLUGIN_SETTINGS_CONTRACT_UNAVAILABLE_REASON,
            PluginSettingsContractResolutionError,
        )

        raise PluginSettingsContractResolutionError(PLUGIN_SETTINGS_CONTRACT_UNAVAILABLE_REASON)
    state: StandardMemorySettingsState = (
        "current"
        if snapshot.plugin_id == schema.plugin_id
        and snapshot.plugin_version == schema.plugin_version
        and snapshot.manifest_digest == schema.manifest_digest
        else "stale"
    )
    return StandardMemorySettingsCurrentness(state=state, snapshot=snapshot)
