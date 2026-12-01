from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.support.extensions.runtime_loading import (
    append_activation_success,
    install_enabled,
    load_manifest,
    write_manifest,
    write_runtime_module,
)
from tests.support.substrate.home import initialized_home


class PluginRuntimeLoadingTests(unittest.TestCase):
    def test_runtime_loading_reports_entrypoint_failure_without_active_provider(self) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as cleanup:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "broken"
            write_runtime_module(
                plugin_dir,
                "broken_runtime",
                "def register(context):\n    raise RuntimeError('fixture boom')\n",
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.broken",
                entrypoint="broken_runtime:register",
                provides=("model.chat.infer",),
            )
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )
            cleanup.callback(result.close)

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_ENTRYPOINT)

    def test_runtime_loading_reports_descriptor_failure_from_context_as_provider_validation(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as cleanup:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "invalid-provider"
            plugin_id = "ai.branespace.fixture.invalid"
            write_runtime_module(
                plugin_dir,
                "invalid_provider_runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        f"        provider_id='{plugin_id}',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id=plugin_id,
                entrypoint="invalid_provider_runtime:register",
                provides=("model.chat.infer",),
            )
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )
            cleanup.callback(result.close)

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, plugin_id)
        self.assertIs(
            plugin_result.state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertEqual(
            plugin_result.detail,
            "python runtime registration failed validation.",
        )

    def test_runtime_loading_malformed_staged_provider_fails_only_that_plugin(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as cleanup:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_root = root / "plugins"
            valid_dir = plugin_root / "valid"
            malformed_dir = plugin_root / "malformed"
            write_runtime_module(
                valid_dir,
                "runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.valid_malformed_guard.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_runtime_module(
                malformed_dir,
                "runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context._provider_descriptors.append(object())",
                        "",
                    ]
                ),
            )
            manifest_paths = (
                write_manifest(
                    valid_dir / "plugin.json",
                    plugin_id="ai.branespace.fixture.valid_malformed_guard",
                    entrypoint="runtime:register",
                    provides=("model.chat.infer",),
                ),
                write_manifest(
                    malformed_dir / "plugin.json",
                    plugin_id="ai.branespace.fixture.malformed_descriptor",
                    entrypoint="runtime:register",
                    provides=("model.chat.infer",),
                ),
            )
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                for manifest_path in manifest_paths:
                    install_enabled(lifecycle, manifest_path)
                    append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )
            cleanup.callback(result.close)

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.valid_malformed_guard.chat",),
        )
        results_by_plugin = {item.plugin_id: item for item in result.plugin_results}
        valid_result = results_by_plugin["ai.branespace.fixture.valid_malformed_guard"]
        self.assertIs(valid_result.state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(valid_result.provider_ids, ("fixture.valid_malformed_guard.chat",))

        malformed_result = results_by_plugin["ai.branespace.fixture.malformed_descriptor"]
        self.assertIs(
            malformed_result.state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertEqual(malformed_result.provider_ids, ())
        self.assertIn("malformed provider descriptor", malformed_result.detail)

    def test_runtime_loading_collects_app_lifecycle_hook_descriptors_without_delivery(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as cleanup:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "startup-hook"
            marker_path = root / "runtime-register-count.txt"
            write_runtime_module(
                plugin_dir,
                "runtime",
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"MARKER = Path({str(marker_path)!r})",
                        "",
                        "def register(context):",
                        "    count = int(MARKER.read_text(encoding='utf-8')) if MARKER.exists() else 0",
                        "    MARKER.write_text(str(count + 1), encoding='utf-8')",
                        "    context.register_app_lifecycle_hook(",
                        "        hook_id='startup',",
                        "        signal_name='app.lifecycle.ready',",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.startup_hook",
                entrypoint="runtime:register",
            )
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )
            cleanup.callback(result.close)

            self.assertEqual(marker_path.read_text(encoding="utf-8"), "1")

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, "ai.branespace.fixture.startup_hook")
        self.assertIs(plugin_result.state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(plugin_result.provider_ids, ())
        self.assertEqual(len(result.app_lifecycle_hooks), 1)
        hook = result.app_lifecycle_hooks[0]
        self.assertEqual(hook.hook_id, "startup")
        self.assertEqual(hook.hook_plugin_id, "ai.branespace.fixture.startup_hook")
        self.assertEqual(hook.signal_name, APP_LIFECYCLE_READY_SIGNAL)

    def test_runtime_loading_collects_lifecycle_handlers_without_delivering_them(self) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            PluginRuntimeLoadState,
            deliver_app_lifecycle_ready,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as cleanup:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            ready_marker = root / "ready-delivered.txt"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"READY_MARKER = Path({str(ready_marker)!r})",
                        "",
                        "async def on_ready(context):",
                        "    READY_MARKER.write_text(",
                        "        f'{context.hook_plugin_id}:{context.hook_id}:{context.signal_name}',",
                        "        encoding='utf-8',",
                        "    )",
                        "",
                        "def register(context):",
                        "    context.register_app_lifecycle_hook(",
                        "        hook_id='startup',",
                        f"        signal_name={APP_LIFECYCLE_READY_SIGNAL!r},",
                        "        handler=on_ready,",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                entrypoint="activated_runtime:register",
                provides=(),
            )
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )
            cleanup.callback(result.close)

            self.assertFalse(ready_marker.exists())
            self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(len(result.app_lifecycle_hooks), 1)
            self.assertEqual(len(result.app_lifecycle_hook_handlers), 1)

            delivery = asyncio.run(deliver_app_lifecycle_ready(result))

            self.assertEqual(delivery.delivered_count, 1)
            self.assertEqual(
                ready_marker.read_text(encoding="utf-8"),
                "ai.branespace.fixture.activated:startup:app.lifecycle.ready",
            )

    def test_load_and_mount_plugin_runtime_loads_without_starting_handlers(self) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            load_and_mount_plugin_runtime,
        )

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as cleanup:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            register_marker = root / "runtime-register-count.txt"
            ready_marker = root / "ready-delivered.txt"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"REGISTER_MARKER = Path({str(register_marker)!r})",
                        f"READY_MARKER = Path({str(ready_marker)!r})",
                        "",
                        "async def on_ready(context):",
                        "    READY_MARKER.write_text(context.hook_id, encoding='utf-8')",
                        "",
                        "def register(context):",
                        "    if REGISTER_MARKER.exists():",
                        "        count = int(REGISTER_MARKER.read_text(encoding='utf-8'))",
                        "    else:",
                        "        count = 0",
                        "    REGISTER_MARKER.write_text(str(count + 1), encoding='utf-8')",
                        "    context.register_app_lifecycle_hook(",
                        "        hook_id='startup',",
                        f"        signal_name={APP_LIFECYCLE_READY_SIGNAL!r},",
                        "        handler=on_ready,",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                entrypoint="activated_runtime:register",
                provides=(),
            )
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            mounted = load_and_mount_plugin_runtime(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )
            cleanup.callback(lambda: asyncio.run(mounted.stop()))

            self.assertEqual(register_marker.read_text(encoding="utf-8"), "1")
            self.assertFalse(ready_marker.exists())
            self.assertFalse(mounted.started)
            self.assertEqual(mounted.runtime_inspection.loaded_plugin_count, 1)
            self.assertTrue(hasattr(mounted.runtime_inspection, "started"))
            self.assertTrue(hasattr(mounted.runtime_inspection, "app_lifecycle_ready_delivery"))
            self.assertFalse(mounted.runtime_inspection.started)
            self.assertIsNone(mounted.runtime_inspection.app_lifecycle_ready_delivery)

            delivery = asyncio.run(mounted.start())

            self.assertEqual(ready_marker.read_text(encoding="utf-8"), "startup")
            self.assertTrue(mounted.runtime_inspection.started)
            self.assertIs(mounted.app_lifecycle_ready_delivery, delivery)
            self.assertIsNotNone(mounted.runtime_inspection.app_lifecycle_ready_delivery)
            self.assertEqual(
                mounted.runtime_inspection.app_lifecycle_ready_delivery.delivered_count,
                1,
            )
            self.assertEqual(
                mounted.runtime_inspection.app_lifecycle_ready_delivery.hook_results[0].state,
                "delivered",
            )

    def test_runtime_loading_excludes_lifecycle_hooks_from_provider_validation_failures(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as cleanup:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "invalid-provider"
            write_runtime_module(
                plugin_dir,
                "runtime",
                "\n".join(
                    [
                        "async def on_ready(context):",
                        "    raise AssertionError('failed plugins must not be delivered')",
                        "",
                        "def register(context):",
                        "    context.register_app_lifecycle_hook(",
                        "        hook_id='startup',",
                        f"        signal_name={APP_LIFECYCLE_READY_SIGNAL!r},",
                        "        handler=on_ready,",
                        "    )",
                        "    context.provide_capability(",
                        "        provider_id='fixture.undeclared.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.invalid_provider_hook",
                entrypoint="runtime:register",
                provides=(),
            )
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )
            cleanup.callback(result.close)

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.app_lifecycle_hooks, ())
        self.assertEqual(result.app_lifecycle_hook_handlers, ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, "ai.branespace.fixture.invalid_provider_hook")
        self.assertIs(
            plugin_result.state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertIn("capability model.chat.infer is not declared", plugin_result.detail)

    def test_runtime_loading_reports_import_time_failure_without_active_provider(self) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as cleanup:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_root = root / "plugins"
            write_runtime_module(
                plugin_root / "runtime-inert",
                "activated_runtime",
                "raise AssertionError('fixture import boom')\n",
            )
            manifest_path = write_manifest(
                plugin_root / "runtime-inert" / "plugin.json",
                plugin_id="ai.branespace.fixture.runtime_inert",
                entrypoint="activated_runtime:register",
                provides=("model.chat.infer",),
            )
            manifest = load_manifest(manifest_path)
            with closing(connect_database(database_path(app_home))) as connection:
                install_enabled(SQLitePluginLifecycleStore(connection), manifest_path)
                append_activation_success(
                    SQLiteEventStore(connection),
                    manifest_path,
                    manifest,
                )

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )
            cleanup.callback(result.close)

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, "ai.branespace.fixture.runtime_inert")
        self.assertIs(
            plugin_result.state,
            PluginRuntimeLoadState.FAILED_IMPORT,
        )
        self.assertEqual(plugin_result.detail, "python runtime entrypoint import failed.")
