"""Disposable plugin source files and runtime-observation readers for HTTP tests."""

from __future__ import annotations

from contextlib import closing
from json import dumps
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    name: str,
    entrypoints: dict[str, str],
    provides: tuple[str, ...] = (),
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": name,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": entrypoints,
                "capabilities": {
                    "provides": [
                        {
                            "name": capability_name,
                            "risk_class": "low",
                        }
                        for capability_name in provides
                    ],
                    "requires": [],
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )


def write_runtime_module(plugin_dir: Path, module_name: str, source: str) -> None:
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / f"{module_name}.py").write_text(source, encoding="utf-8")


def source_manifest_digest(source_root: Path, plugin_id: str) -> str:
    record = next(
        record
        for record in discover_source_plugins((source_root,)).records
        if record.manifest.id == plugin_id
    )
    return manifest_contract_digest(record.manifest)


def runtime_register_count(marker_path: Path) -> int:
    if not marker_path.exists():
        return 0
    return int(marker_path.read_text(encoding="utf-8"))


def read_plugin_runtime_observation_events(app_home: Path):
    from branespace.app.services.extensions.runtime import (
        PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
    )

    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type == PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE
        )
