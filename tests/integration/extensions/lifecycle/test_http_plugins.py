from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from inspect import Parameter, signature
from pathlib import Path
from textwrap import dedent, indent

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.main import create_server_app
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from tests.support.extensions.http_plugins import (
    read_plugin_runtime_observation_events,
    runtime_register_count,
    source_manifest_digest,
    write_manifest,
    write_runtime_module,
)
from tests.support.plugins.lifecycle import install_lifecycle_record


def _activated_server(
    root: Path, plugin_id: str, name: str, source: str, *, provides: tuple[str, ...] = ()
):
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
    source_root = root / "plugin-sources"
    plugin_dir = source_root / plugin_id.removeprefix("ai.branespace.")
    manifest_path = plugin_dir / "plugin.json"
    write_runtime_module(plugin_dir, "activated_runtime", dedent(source))
    write_manifest(
        manifest_path,
        plugin_id=plugin_id,
        name=name,
        entrypoints={"python": "activated_runtime:register"},
        provides=provides,
    )
    install_lifecycle_record(
        app_home,
        plugin_id=plugin_id,
        name=name,
        state=PluginLifecycleState.ENABLED,
        source_root=str(source_root),
        manifest_path=str(manifest_path),
    )
    activation = activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    app = create_server_app(app_home=app_home, plugin_source_roots=(source_root,))
    return app, app_home, activation


def _ready_hook(body: str) -> str:
    return f"""async def on_ready(context):
{indent(body, "    ")}

def register(context):
    context.register_app_lifecycle_hook(
        hook_id='startup',
        signal_name='app.lifecycle.ready',
        handler=on_ready,
    )
"""


class HttpPluginSurfaceTests(unittest.TestCase):
    def test_server_composition_contains_sqlite_valid_oversized_activation_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            plugin_id = "ai.branespace.fixture.oversized"
            manifest_path = app_home / "plugins" / "fixture.oversized" / "plugin.json"
            write_manifest(manifest_path, plugin_id=plugin_id, name="Oversized", entrypoints={})
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Oversized",
                state=PluginLifecycleState.ENABLED,
                source_root=str(app_home / "plugins"),
                manifest_path=str(manifest_path),
            )
            payload_json = '{"n":' + ("9" * 5_000) + "}"
            with closing(connect_database(database_path(app_home))) as connection:
                cursor = connection.execute(
                    "INSERT INTO events (id, event_type, actor_id, source, payload_json) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        "oversized-activation-event",
                        "kernel.plugin.activation.succeeded",
                        None,
                        "kernel.plugins",
                        payload_json,
                    ),
                )
                connection.execute(
                    "UPDATE plugin_lifecycle SET activation_event_id = ?, "
                    "activation_event_sequence = ? WHERE plugin_id = ?",
                    ("oversized-activation-event", cursor.lastrowid, plugin_id),
                )
                connection.commit()

            with self.assertRaisesRegex(
                CoreStorageUnavailable, "Current storage admission is unavailable or changed"
            ):
                create_server_app(app_home=app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteEventStore(connection).append(
                    event_type="fixture.head.settled",
                    actor_id=None,
                    source="fixture.head",
                    payload={},
                )

            with self.assertRaisesRegex(
                PluginConfigurationStorageError, "Selected runtime storage facts are unavailable"
            ):
                create_server_app(app_home=app_home)

    def test_plugin_mutation_commands_require_explicit_command_origin(self) -> None:
        for command in (install_plugin, enable_plugin, disable_plugin, activate_plugin):
            with self.subTest(command=command.__name__):
                command_origin = signature(command).parameters["command_origin"]

                self.assertEqual(command_origin.kind, Parameter.KEYWORD_ONLY)
                self.assertIs(command_origin.default, Parameter.empty)

    def test_plugins_endpoint_projects_source_and_durable_lifecycle_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_selected_core(app_home)
            (app_home / "plugins").mkdir(exist_ok=True)
            plugin_source_root = root / "plugin-sources"
            enabled_manifest = plugin_source_root / "fixture.enabled" / "plugin.json"
            source_only_manifest = plugin_source_root / "fixture.source_only" / "plugin.json"
            enabled_plugin_id = "ai.branespace.fixture.enabled"
            source_only_plugin_id = "ai.branespace.fixture.source_only"
            write_manifest(
                enabled_manifest,
                plugin_id=enabled_plugin_id,
                name="Enabled Plugin",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            write_manifest(
                source_only_manifest,
                plugin_id=source_only_plugin_id,
                name="Source Only Plugin",
                entrypoints={},
            )
            install_lifecycle_record(
                app_home,
                plugin_id=enabled_plugin_id,
                name="Enabled Plugin",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(enabled_manifest),
            )

            with TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ) as client:
                response = client.get("/api/v1/plugins")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "source_roots": [str(plugin_source_root), str(app_home / "plugins")],
                    "source_discovered_count": 2,
                    "source_error_count": 0,
                    "source_conflict_count": 0,
                    "source_errors": [],
                    "source_conflicts": [],
                    "lifecycle_record_count": 1,
                    "lifecycle_error": None,
                    "activation_error": None,
                    "entries": [
                        {
                            "plugin_id": enabled_plugin_id,
                            "name": "Enabled Plugin",
                            "version": "0.1.0",
                            "source_discovered": True,
                            "manifest_path": str(enabled_manifest.resolve()),
                            "source_version": "0.1.0",
                            "source_manifest_digest": source_manifest_digest(
                                plugin_source_root, enabled_plugin_id
                            ),
                            "installed": True,
                            "lifecycle_version": "0.1.0",
                            "lifecycle_state": "enabled",
                            "enabled": True,
                            "activated": False,
                            "installed_release_activated": False,
                            "runtime_loaded": False,
                            "source_only": False,
                            "summary": None,
                            "description": None,
                            "preview": None,
                            "runtime_reconciliation_required": None,
                        },
                        {
                            "plugin_id": source_only_plugin_id,
                            "name": "Source Only Plugin",
                            "version": "0.1.0",
                            "source_discovered": True,
                            "manifest_path": str(source_only_manifest.resolve()),
                            "source_version": "0.1.0",
                            "source_manifest_digest": source_manifest_digest(
                                plugin_source_root, source_only_plugin_id
                            ),
                            "installed": False,
                            "lifecycle_version": None,
                            "lifecycle_state": None,
                            "enabled": False,
                            "activated": False,
                            "installed_release_activated": False,
                            "runtime_loaded": False,
                            "source_only": False,
                            "summary": None,
                            "description": None,
                            "preview": None,
                            "runtime_reconciliation_required": None,
                        },
                    ],
                },
            )

    def test_plugins_endpoint_reports_runtime_loaded_from_server_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.loaded" / "plugin.json"
            plugin_id = "ai.branespace.fixture.loaded"
            runtime_marker = root / "runtime-register-count.txt"
            app, _, _ = _activated_server(
                root,
                plugin_id,
                "Loaded Plugin",
                f"""\
                from pathlib import Path
                MARKER = Path({str(runtime_marker)!r})

                def register(context):
                    count = int(MARKER.read_text(encoding='utf-8')) if MARKER.exists() else 0
                    MARKER.write_text(str(count + 1), encoding='utf-8')
                    context.provide_capability(
                        provider_id='fixture.chat.default',
                        capability_name='model.chat.infer',
                        risk_class='low',
                    )
                """,
                provides=("model.chat.infer",),
            )
            with TestClient(app) as client:
                first_response = client.get("/api/v1/plugins")
                second_response = client.get("/api/v1/plugins")

            self.assertEqual(first_response.status_code, 200)
            self.assertEqual(second_response.status_code, 200)
            self.assertEqual(runtime_register_count(runtime_marker), 1)
            self.assertEqual(
                first_response.json()["entries"],
                [
                    {
                        "plugin_id": plugin_id,
                        "name": "Loaded Plugin",
                        "version": "0.1.0",
                        "source_discovered": True,
                        "manifest_path": str(manifest_path.resolve()),
                        "source_version": "0.1.0",
                        "source_manifest_digest": source_manifest_digest(
                            plugin_source_root, plugin_id
                        ),
                        "installed": True,
                        "lifecycle_version": "0.1.0",
                        "lifecycle_state": "enabled",
                        "enabled": True,
                        "activated": True,
                        "installed_release_activated": True,
                        "runtime_loaded": True,
                        "source_only": False,
                        "summary": None,
                        "description": None,
                        "preview": None,
                        "runtime_reconciliation_required": False,
                    }
                ],
            )

    def test_plugin_runtime_endpoint_reports_server_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            plugin_source_root = root / "plugin-sources"
            plugin_id = "ai.branespace.fixture.loaded"
            runtime_marker = root / "runtime-register-count.txt"
            app, app_home, activation_result = _activated_server(
                root,
                plugin_id,
                "Loaded Plugin",
                f"""\
                from pathlib import Path
                MARKER = Path({str(runtime_marker)!r})

                def handle(*args, **kwargs):
                    raise AssertionError('provider handler must not be invoked')

                def register(context):
                    count = int(MARKER.read_text(encoding='utf-8')) if MARKER.exists() else 0
                    MARKER.write_text(str(count + 1), encoding='utf-8')
                    context.register_app_lifecycle_hook(
                        hook_id='startup',
                        signal_name='app.lifecycle.ready',
                    )
                    context.provide_capability(
                        provider_id='fixture.chat.default',
                        capability_name='model.chat.infer',
                        risk_class='low',
                        handler=handle,
                    )
                """,
                provides=("model.chat.infer",),
            )
            client = TestClient(app)
            first_response = client.get("/api/v1/plugins/runtime")
            second_response = client.get("/api/v1/plugins/runtime")
            with TestClient(app):
                pass

            self.assertEqual(first_response.status_code, 200)
            self.assertEqual(second_response.status_code, 200)
            self.assertEqual(runtime_register_count(runtime_marker), 1)
            self.assertEqual(second_response.json(), first_response.json())
            self.assertEqual(
                first_response.json(),
                {
                    "runtime_generation_id": (
                        app.state.plugin_runtime.computer_resources.host_generation_id
                    ),
                    "source_roots": [str(plugin_source_root), str(app_home / "plugins")],
                    "source_error_count": 0,
                    "source_conflict_count": 0,
                    "lifecycle_error": None,
                    "activation_error": None,
                    "loaded_plugin_count": 1,
                    "skipped_not_activated_count": 0,
                    "skipped_no_runtime_entrypoint_count": 0,
                    "failed_import_count": 0,
                    "failed_entrypoint_count": 0,
                    "failed_provider_validation_count": 0,
                    "active_provider_count": 1,
                    "provider_handler_count": 1,
                    "provider_contract_sidecar_count": 0,
                    "provider_contract_sidecar_omitted_count": 0,
                    "activated_plugin_count": 1,
                    "activated_plugin_omitted_count": 0,
                    "app_lifecycle_hook_count": 1,
                    "started": False,
                    "app_lifecycle_ready_delivery": None,
                    "plugin_results": [
                        {
                            "plugin_id": plugin_id,
                            "state": "loaded",
                            "detail": "runtime loaded",
                            "provider_ids": ["fixture.chat.default"],
                            "provider_handler_ids": ["fixture.chat.default"],
                        }
                    ],
                    "active_providers": [
                        {
                            "provider_id": "fixture.chat.default",
                            "provider_plugin_id": plugin_id,
                            "capability_name": "model.chat.infer",
                            "risk_class": "low",
                            "handler_registered": True,
                        }
                    ],
                    "provider_contract_sidecars": [],
                    "activated_plugins": [
                        {
                            "plugin_id": plugin_id,
                            "manifest_digest": activation_result.manifest_digest,
                            "runtime_artifact_revision": None,
                        }
                    ],
                    "app_lifecycle_hooks": [
                        {
                            "hook_id": "startup",
                            "hook_plugin_id": plugin_id,
                            "signal_name": "app.lifecycle.ready",
                        }
                    ],
                },
            )

    def test_create_server_app_mounts_plugin_runtime_without_starting_lifecycle_hooks(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import MountedPluginRuntime

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            plugin_id = "ai.branespace.fixture.loaded"
            register_marker = root / "runtime-register-count.txt"
            ready_marker = root / "ready-delivered.txt"
            app, _, _ = _activated_server(
                root,
                plugin_id,
                "Loaded Plugin",
                f"""\
                from pathlib import Path
                REGISTER_MARKER = Path({str(register_marker)!r})
                READY_MARKER = Path({str(ready_marker)!r})

                async def on_ready(context):
                    READY_MARKER.write_text(context.hook_id, encoding='utf-8')

                def register(context):
                    if REGISTER_MARKER.exists():
                        count = int(REGISTER_MARKER.read_text(encoding='utf-8'))
                    else:
                        count = 0
                    REGISTER_MARKER.write_text(str(count + 1), encoding='utf-8')
                    context.register_app_lifecycle_hook(
                        hook_id='startup',
                        signal_name='app.lifecycle.ready',
                        handler=on_ready,
                    )
                """,
            )

            self.assertEqual(runtime_register_count(register_marker), 1)
            self.assertFalse(ready_marker.exists())
            self.assertIsInstance(app.state.plugin_runtime, MountedPluginRuntime)
            self.assertFalse(app.state.plugin_runtime.started)

            response = TestClient(app).get("/api/v1/plugins/runtime")

            self.assertEqual(response.status_code, 200)
            self.assertFalse(ready_marker.exists())
            self.assertFalse(app.state.plugin_runtime.started)
            self.assertEqual(response.json()["loaded_plugin_count"], 1)
            self.assertIn("started", response.json())
            self.assertIn("app_lifecycle_ready_delivery", response.json())
            self.assertFalse(response.json()["started"])
            self.assertIsNone(response.json()["app_lifecycle_ready_delivery"])
            with TestClient(app):
                pass

    def test_server_lifespan_starts_mounted_plugin_runtime_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            plugin_id = "ai.branespace.fixture.loaded"
            ready_marker = root / "ready-delivered-count.txt"
            app, _, _ = _activated_server(
                root,
                plugin_id,
                "Loaded Plugin",
                f"""\
                from pathlib import Path
                READY_MARKER = Path({str(ready_marker)!r})

                async def on_ready(context):
                    if READY_MARKER.exists():
                        count = int(READY_MARKER.read_text(encoding='utf-8'))
                    else:
                        count = 0
                    READY_MARKER.write_text(str(count + 1), encoding='utf-8')

                def register(context):
                    context.register_app_lifecycle_hook(
                        hook_id='startup',
                        signal_name='app.lifecycle.ready',
                        handler=on_ready,
                    )
                """,
            )

            self.assertFalse(ready_marker.exists())
            self.assertFalse(app.state.plugin_runtime.started)

            with TestClient(app) as client:
                self.assertEqual(ready_marker.read_text(encoding="utf-8"), "1")
                self.assertTrue(app.state.plugin_runtime.started)
                first_response = client.get("/api/v1/plugins/runtime")
                second_response = client.get("/api/v1/plugins/runtime")

            self.assertEqual(first_response.status_code, 200)
            self.assertEqual(second_response.status_code, 200)
            self.assertEqual(ready_marker.read_text(encoding="utf-8"), "1")
            self.assertEqual(
                app.state.plugin_runtime.app_lifecycle_ready_delivery.delivered_count,
                1,
            )
            self.assertIn("started", first_response.json())
            self.assertIn("app_lifecycle_ready_delivery", first_response.json())
            self.assertTrue(first_response.json()["started"])
            self.assertEqual(
                first_response.json()["app_lifecycle_ready_delivery"],
                {
                    "signal_name": "app.lifecycle.ready",
                    "delivered_count": 1,
                    "skipped_count": 0,
                    "failed_count": 0,
                    "hook_results": [
                        {
                            "hook_id": "startup",
                            "hook_plugin_id": plugin_id,
                            "signal_name": "app.lifecycle.ready",
                            "state": "delivered",
                            "detail": "delivered",
                        }
                    ],
                },
            )
            self.assertEqual(second_response.json(), first_response.json())

    def test_server_lifespan_records_plugin_runtime_observation_event(self) -> None:
        from branespace.app.services.extensions.runtime import (
            PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
            PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            plugin_id = "ai.branespace.fixture.observer"
            app, app_home, _ = _activated_server(
                root,
                plugin_id,
                "Observer Plugin",
                _ready_hook(
                    "context.record_observation(\n"
                    "    kind='ready',\n"
                    "    data={'detail': 'prepared'},\n"
                    ")"
                ),
            )

            self.assertEqual(read_plugin_runtime_observation_events(app_home), ())

            with TestClient(app) as client:
                response = client.get("/api/v1/plugins/runtime")

            events = read_plugin_runtime_observation_events(app_home)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].event_type, PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE)
            self.assertEqual(events[0].source, PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE)
            self.assertEqual(events[0].actor_id, plugin_id)
            self.assertEqual(
                events[0].payload,
                {
                    "plugin_id": plugin_id,
                    "hook_id": "startup",
                    "signal_name": "app.lifecycle.ready",
                    "kind": "ready",
                    "data": {"detail": "prepared"},
                },
            )
            self.assertEqual(
                response.json()["app_lifecycle_ready_delivery"]["delivered_count"],
                1,
            )
            self.assertEqual(
                response.json()["app_lifecycle_ready_delivery"]["failed_count"],
                0,
            )

    def test_read_only_plugin_runtime_http_request_does_not_record_observation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            plugin_id = "ai.branespace.fixture.observer"
            app, app_home, _ = _activated_server(
                root,
                plugin_id,
                "Observer Plugin",
                _ready_hook("context.record_observation(kind='ready')"),
            )
            response = TestClient(app).get("/api/v1/plugins/runtime")

            self.assertEqual(response.status_code, 200)
            self.assertFalse(app.state.plugin_runtime.started)
            self.assertIsNone(response.json()["app_lifecycle_ready_delivery"])
            self.assertEqual(read_plugin_runtime_observation_events(app_home), ())
            with TestClient(app):
                pass

    def test_malformed_plugin_runtime_observation_fails_hook_without_event(self) -> None:
        from branespace.app.services.extensions.runtime import AppLifecycleHookDeliveryState

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            plugin_id = "ai.branespace.fixture.observer"
            app, app_home, _ = _activated_server(
                root,
                plugin_id,
                "Observer Plugin",
                _ready_hook("context.record_observation(kind='ready', data=[])"),
            )

            with TestClient(app) as client:
                response = client.get("/api/v1/plugins/runtime")

            delivery = app.state.plugin_runtime.app_lifecycle_ready_delivery
            self.assertEqual(response.status_code, 200)
            self.assertEqual(read_plugin_runtime_observation_events(app_home), ())
            self.assertEqual(delivery.delivered_count, 0)
            self.assertEqual(delivery.failed_count, 1)
            self.assertEqual(delivery.hook_results[0].state, AppLifecycleHookDeliveryState.FAILED)
            self.assertEqual(delivery.hook_results[0].detail, "app lifecycle hook failed.")
            self.assertEqual(
                response.json()["app_lifecycle_ready_delivery"]["failed_count"],
                1,
            )
            self.assertEqual(
                response.json()["app_lifecycle_ready_delivery"]["hook_results"][0]["detail"],
                "app lifecycle hook failed.",
            )
            self.assertNotIn("data must be a JSON object", response.text)

    def test_server_lifespan_records_lifecycle_hook_failure_without_failing_startup(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import AppLifecycleHookDeliveryState

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            plugin_id = "ai.branespace.fixture.failed"
            app, _, _ = _activated_server(
                root,
                plugin_id,
                "Failed Plugin",
                _ready_hook("raise RuntimeError('fixture ready failure')"),
            )

            with TestClient(app) as client:
                response = client.get("/api/v1/plugins/runtime")

            delivery = app.state.plugin_runtime.app_lifecycle_ready_delivery
            self.assertEqual(response.status_code, 200)
            self.assertEqual(delivery.delivered_count, 0)
            self.assertEqual(delivery.failed_count, 1)
            self.assertEqual(delivery.hook_results[0].state, AppLifecycleHookDeliveryState.FAILED)
            self.assertEqual(delivery.hook_results[0].detail, "app lifecycle hook failed.")
            self.assertIn("started", response.json())
            self.assertIn("app_lifecycle_ready_delivery", response.json())
            self.assertTrue(response.json()["started"])
            self.assertEqual(
                response.json()["app_lifecycle_ready_delivery"]["failed_count"],
                1,
            )
            self.assertEqual(
                response.json()["app_lifecycle_ready_delivery"]["hook_results"][0]["state"],
                "failed",
            )
            self.assertEqual(
                response.json()["app_lifecycle_ready_delivery"]["hook_results"][0]["detail"],
                "app lifecycle hook failed.",
            )
            self.assertNotIn("fixture ready failure", response.text)

    def test_plugin_preflight_endpoint_projects_enabled_plugin_readiness(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_selected_core(app_home)
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.enabled" / "plugin.json"
            plugin_id = "ai.branespace.fixture.enabled"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                name="Enabled Plugin",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Enabled Plugin",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            with TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ) as client:
                response = client.get("/api/v1/plugins/preflight")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "source_roots": [str(plugin_source_root), str(app_home / "plugins")],
                    "source_discovered_count": 1,
                    "source_error_count": 0,
                    "source_conflict_count": 0,
                    "source_errors": [],
                    "source_conflicts": [],
                    "lifecycle_record_count": 1,
                    "lifecycle_error": None,
                    "eligible_count": 1,
                    "blocked_count": 0,
                    "skipped_count": 0,
                    "entries": [
                        {
                            "plugin_id": plugin_id,
                            "name": "Enabled Plugin",
                            "lifecycle_state": "enabled",
                            "lifecycle_version": "0.1.0",
                            "preflight_state": "eligible",
                            "manifest_version": "0.1.0",
                            "manifest_path": str(manifest_path.resolve()),
                            "blockers": [],
                        }
                    ],
                },
            )


if __name__ == "__main__":
    unittest.main()
