from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from branespace.kernel.domain.json_values import (
    JsonValueValidationError,
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.domain.plugins import (
    ManifestValidationPhase,
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.services.plugins.manifest_loader import validate_plugin_manifest


def load_plugin_manifest(
    path: str | Path,
    *,
    phase: ManifestValidationPhase = ManifestValidationPhase.ACTIVATION,
) -> PluginManifest:
    manifest_path = Path(path)
    try:
        value = json.loads(
            manifest_path.read_text(encoding="utf-8"),
            object_pairs_hook=json_object_without_duplicate_keys,
        )
    except (ValueError, RecursionError) as exc:
        raise PluginManifestValidationError("plugin manifest must be valid JSON.") from exc

    try:
        value = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise PluginManifestValidationError("plugin manifest must be valid JSON.") from exc

    if not isinstance(value, Mapping):
        raise PluginManifestValidationError("plugin manifest must be a JSON object.")

    return validate_plugin_manifest(value, phase=phase)
