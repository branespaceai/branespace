from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from json import dumps, loads
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest


class ActivatedPluginContractQueryTests(unittest.TestCase):
    def test_lists_only_contracts_from_currently_activated_plugins(self) -> None:
        from branespace.app.services.extensions.management.activated_contracts import (
            list_activated_plugin_contracts,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            app_home = ensure_home(root / ".branespace")
            plugin_source_root = root / "plugins"
            activated_path = write_manifest(
                plugin_source_root / "activated" / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                provides=("fixture.answer",),
                requires=("fixture.model",),
                brane_types=("fixture.message",),
                relation_types=("fixture.references",),
                event_types=("fixture.message.created",),
                projections=("fixture.messages",),
                streams=("fixture.tokens",),
                settings_schema={
                    "type": "object",
                    "properties": {"model": {"type": "string"}},
                },
            )
            disabled_path = write_manifest(
                plugin_source_root / "disabled" / "plugin.json",
                plugin_id="ai.branespace.fixture.disabled",
                event_types=("fixture.disabled",),
            )
            failed_path = write_manifest(
                plugin_source_root / "failed" / "plugin.json",
                plugin_id="ai.branespace.fixture.failed",
                event_types=("fixture.failed",),
            )
            stale_path = write_manifest(
                plugin_source_root / "stale" / "plugin.json",
                plugin_id="ai.branespace.fixture.stale",
                event_types=("fixture.stale.changed",),
            )
            write_manifest(
                plugin_source_root / "source-only" / "plugin.json",
                plugin_id="ai.branespace.fixture.source_only",
                provides=("fixture.source_only",),
                event_types=("fixture.source_only",),
            )
            initialize_selected_core(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, activated_path)
                install_enabled(lifecycle, failed_path)
                install_enabled(lifecycle, stale_path)
                install_disabled(lifecycle, disabled_path)
                activated_manifest = load_manifest(activated_path)
                disabled_manifest = load_manifest(disabled_path)
                failed_manifest = load_manifest(failed_path)
                stale_old_manifest = plugin_manifest(
                    plugin_id="ai.branespace.fixture.stale",
                    event_types=("fixture.stale.old",),
                )
                append_activation_success(events, activated_path, activated_manifest)
                append_activation_success(events, disabled_path, disabled_manifest)
                append_activation_failure(events, failed_path, failed_manifest)
                append_activation_success(events, stale_path, stale_old_manifest)

            result = list_activated_plugin_contracts(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertIsNone(result.lifecycle_error)
        self.assertIsNone(result.activation_error)
        self.assertEqual(result.source_discovered_count, 5)
        self.assertEqual(result.activated_plugin_count, 1)
        self.assertEqual(result.declared_contract_count, 5)
        self.assertEqual(result.capability_declared_count, 2)
        self.assertEqual(result.settings_schema_count, 1)
        self.assertEqual(
            [(item.plugin_id, item.manifest_path) for item in result.activated_plugins],
            [("ai.branespace.fixture.activated", str(activated_path))],
        )
        self.assertEqual(
            [(item.kind, item.contract_name, item.plugin_id) for item in result.contracts],
            [
                ("brane_type", "fixture.message", "ai.branespace.fixture.activated"),
                (
                    "event_type",
                    "fixture.message.created",
                    "ai.branespace.fixture.activated",
                ),
                ("projection", "fixture.messages", "ai.branespace.fixture.activated"),
                (
                    "relation_type",
                    "fixture.references",
                    "ai.branespace.fixture.activated",
                ),
                ("stream", "fixture.tokens", "ai.branespace.fixture.activated"),
            ],
        )
        self.assertEqual(
            [
                (item.capability_name, item.direction, item.plugin_id)
                for item in result.capabilities
            ],
            [
                ("fixture.answer", "provides", "ai.branespace.fixture.activated"),
                ("fixture.model", "requires", "ai.branespace.fixture.activated"),
            ],
        )
        self.assertEqual(
            [schema.plugin_id for schema in result.settings_schemas],
            ["ai.branespace.fixture.activated"],
        )

    def test_missing_database_returns_diagnostics_without_creating_home(self) -> None:
        from branespace.app.services.extensions.management.activated_contracts import (
            list_activated_plugin_contracts,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            app_home = root / ".branespace"
            plugin_source_root = root / "plugins"
            write_manifest(
                plugin_source_root / "source" / "plugin.json",
                plugin_id="ai.branespace.fixture.source",
                event_types=("fixture.source",),
            )

            result = list_activated_plugin_contracts(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertFalse(app_home.exists())

        self.assertEqual(result.source_discovered_count, 1)
        self.assertEqual(result.activated_plugin_count, 0)
        self.assertEqual(result.lifecycle_error, "selected storage unavailable")
        self.assertEqual(result.activation_error, "selected storage unavailable")


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    brane_types: tuple[str, ...] = (),
    relation_types: tuple[str, ...] = (),
    event_types: tuple[str, ...] = (),
    projections: tuple[str, ...] = (),
    streams: tuple[str, ...] = (),
    settings_schema: dict[str, object] | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": {"python": "fixture.module:Plugin"},
                "capabilities": {
                    "provides": [
                        {"name": capability, "risk_class": "low"} for capability in provides
                    ],
                    "requires": list(requires),
                },
                "brane_types": list(brane_types),
                "relation_types": list(relation_types),
                "event_types": list(event_types),
                "projections": list(projections),
                "streams": list(streams),
                "migrations": [],
                "settings_schema": settings_schema if settings_schema is not None else {},
            }
        ),
        encoding="utf-8",
    )
    return path


def load_manifest(path: Path) -> PluginManifest:
    return PluginManifest.from_mapping(loads(path.read_text(encoding="utf-8")))


def plugin_manifest(
    *,
    plugin_id: str,
    event_types: tuple[str, ...] = (),
) -> PluginManifest:
    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {"python": "fixture.module:Plugin"},
            "capabilities": {"provides": [], "requires": []},
            "brane_types": [],
            "relation_types": [],
            "event_types": list(event_types),
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
        }
    )


def install_enabled(lifecycle: SQLitePluginLifecycleStore, manifest_path: Path) -> None:
    manifest = load_manifest(manifest_path)
    lifecycle.install(
        plugin_id=manifest.id,
        name=manifest.name,
        version=manifest.version,
        source_root=str(manifest_path.parent.parent),
        manifest_path=str(manifest_path),
    )
    lifecycle.update_state(plugin_id=manifest.id, state=PluginLifecycleState.ENABLED)


def install_disabled(lifecycle: SQLitePluginLifecycleStore, manifest_path: Path) -> None:
    manifest = load_manifest(manifest_path)
    lifecycle.install(
        plugin_id=manifest.id,
        name=manifest.name,
        version=manifest.version,
        source_root=str(manifest_path.parent.parent),
        manifest_path=str(manifest_path),
    )


def append_activation_success(
    events: SQLiteEventStore,
    manifest_path: Path,
    manifest: PluginManifest,
) -> None:
    events.append(
        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        actor_id=None,
        source=PLUGIN_EVENT_SOURCE,
        payload={
            "plugin_id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "manifest_path": str(manifest_path),
            "manifest_digest": manifest_contract_digest(manifest),
        },
    )


def append_activation_failure(
    events: SQLiteEventStore,
    manifest_path: Path,
    manifest: PluginManifest,
) -> None:
    events.append(
        event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
        actor_id=None,
        source=PLUGIN_EVENT_SOURCE,
        payload={
            "plugin_id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "manifest_path": str(manifest_path),
            "manifest_digest": manifest_contract_digest(manifest),
            "failure_code": "activation_manifest_invalid",
            "failure_detail": "fixture failure",
        },
    )


if __name__ == "__main__":
    unittest.main()
