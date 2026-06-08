from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from branespace.kernel.domain.plugins import PluginManifest, PluginManifestValidationError


def load_plugin_manifest(path: str | Path) -> PluginManifest:
    manifest_path = Path(path)
    try:
        value = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PluginManifestValidationError("plugin manifest must be valid JSON.") from exc

    if not isinstance(value, Mapping):
        raise PluginManifestValidationError("plugin manifest must be a JSON object.")

    return PluginManifest.from_mapping(dict(value))
