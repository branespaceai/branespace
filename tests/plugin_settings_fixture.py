from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from branespace.app.services.plugins.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN

MEMORY_SETTINGS_PLUGIN_ID = "ai.branespace.fixture.memory_settings"
MEMORY_SETTINGS_PLUGIN_VERSION = "0.1.0"


def memory_settings_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "retention_target": model_selector_schema("model.infer"),
            "embedding_target": model_selector_schema("model.embed"),
            "label": {"type": "string"},
        },
        "required": ["retention_target", "embedding_target"],
    }


def model_selector_schema(capability_name: str) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "provider_id": {"type": "string"},
            "model_id": {"type": "string"},
        },
        "required": ["provider_id", "model_id"],
        "x-branespace-options": {
            "kind": "capability-model-selector",
            "capability": capability_name,
            "cardinality": "one",
        },
    }


def write_memory_settings_fixture(
    source_root: Path,
    *,
    schema: dict[str, Any] | None = None,
) -> Path:
    plugin_dir = source_root / "memory_settings"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": MEMORY_SETTINGS_PLUGIN_ID,
        "name": "Memory Settings Fixture",
        "version": MEMORY_SETTINGS_PLUGIN_VERSION,
        "type": "feature",
        "entrypoints": {"python": "runtime:register"},
        "runtime_artifacts": ["runtime.py"],
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": memory_settings_schema() if schema is None else schema,
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    (plugin_dir / "runtime.py").write_text(
        "from __future__ import annotations\n\n\ndef register(context):\n    return None\n",
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def install_enable_activate(
    app_home: Path,
    *,
    plugin_id: str,
    source_roots: tuple[Path, ...],
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    result = activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    if not result.activated:
        raise AssertionError(f"fixture activation failed: {result.failure_detail}")
