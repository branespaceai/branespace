from __future__ import annotations

from collections.abc import Mapping

from branespace.kernel.domain.extensions.plugins import (
    ManifestValidationPhase,
    PluginManifest,
)


def validate_plugin_manifest(
    manifest_data: Mapping[str, object],
    *,
    phase: ManifestValidationPhase = ManifestValidationPhase.ACTIVATION,
) -> PluginManifest:
    if phase is ManifestValidationPhase.SOURCE:
        return PluginManifest.from_source_mapping(dict(manifest_data))
    return PluginManifest.from_mapping(dict(manifest_data))
