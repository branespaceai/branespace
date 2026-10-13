from __future__ import annotations

import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.support.extensions.runtime_loading import (
    append_activation_success,
    assert_no_plugin_origin_modules,
    install_enabled,
    load_manifest,
    write_manifest,
    write_runtime_module,
    write_runtime_package,
)


class PluginRuntimeLoadingTests(unittest.TestCase):
    def test_runtime_loading_isolates_dotted_module_cache_per_plugin_directory(self) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            one_dir = plugin_root / "one"
            two_dir = plugin_root / "two"
            write_runtime_package(
                one_dir,
                "shared_runtime",
                "entry",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.one.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_runtime_package(
                two_dir,
                "shared_runtime",
                "entry",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.two.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            one_path = write_manifest(
                one_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.one",
                entrypoint="shared_runtime.entry:register",
                provides=("model.chat.infer",),
            )
            two_path = write_manifest(
                two_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.two",
                entrypoint="shared_runtime.entry:register",
                provides=("model.chat.infer",),
            )
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                for manifest_path in (one_path, two_path):
                    install_enabled(lifecycle, manifest_path)
                    append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.one.chat", "fixture.two.chat"),
        )
        self.assertEqual(
            {
                descriptor.provider_id: descriptor.provider_plugin_id
                for descriptor in result.active_capabilities.descriptors_for("model.chat.infer")
            },
            {
                "fixture.one.chat": "ai.branespace.fixture.one",
                "fixture.two.chat": "ai.branespace.fixture.two",
            },
        )
        self.assertEqual(
            {item.plugin_id: (item.state, item.provider_ids) for item in result.plugin_results},
            {
                "ai.branespace.fixture.one": (
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.one.chat",),
                ),
                "ai.branespace.fixture.two": (
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.two.chat",),
                ),
            },
        )

    def test_package_runtime_entrypoint_supports_plugin_local_lazy_import(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "lazy"
            write_runtime_package(
                plugin_dir,
                "runtime_pkg",
                "entry",
                "\n".join(
                    [
                        "def register(context):",
                        "    from .helper import provider_id",
                        "    context.provide_capability(",
                        "        provider_id=provider_id,",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            (plugin_dir / "runtime_pkg" / "helper.py").write_text(
                "provider_id = 'fixture.lazy.chat'\n",
                encoding="utf-8",
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.lazy",
                entrypoint="runtime_pkg.entry:register",
                provides=("model.chat.infer",),
            )
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

            self.assertNotIn(str(plugin_dir), sys.path)
            assert_no_plugin_origin_modules(
                ("runtime_pkg", "runtime_pkg.entry", "runtime_pkg.helper"),
                (plugin_dir,),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.lazy.chat",),
        )
        self.assertEqual(len(result.plugin_results), 1)
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(result.plugin_results[0].provider_ids, ("fixture.lazy.chat",))

    def test_runtime_loading_restores_sys_path_after_runtime_mutation(self) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "path-mutating"
            (plugin_dir / "helpers").mkdir(parents=True, exist_ok=True)
            write_runtime_module(
                plugin_dir,
                "path_mutating_runtime",
                "\n".join(
                    [
                        "import sys",
                        "from pathlib import Path",
                        "",
                        "def register(context):",
                        "    plugin_dir = Path(__file__).parent",
                        "    sys.path.insert(0, str(plugin_dir))",
                        "    sys.path.insert(0, str(plugin_dir / 'helpers'))",
                        "    context.provide_capability(",
                        "        provider_id='fixture.path_mutating.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.path_mutating",
                entrypoint="path_mutating_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            original_sys_path = tuple(sys.path)
            try:
                result = load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(plugin_root,),
                )

                self.assertEqual(tuple(sys.path), original_sys_path)
            finally:
                sys.path[:] = original_sys_path

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.path_mutating.chat",),
        )
        self.assertEqual(len(result.plugin_results), 1)
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(
            result.plugin_results[0].provider_ids,
            ("fixture.path_mutating.chat",),
        )

    def test_runtime_loading_isolates_lazy_helper_imports_per_plugin_directory(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            one_dir = plugin_root / "one"
            two_dir = plugin_root / "two"
            for plugin_dir, provider_id in (
                (one_dir, "fixture.lazy_one.chat"),
                (two_dir, "fixture.lazy_two.chat"),
            ):
                write_runtime_package(
                    plugin_dir,
                    "runtime_pkg",
                    "entry",
                    "\n".join(
                        [
                            "def handle(_request):",
                            "    from .helper import provider_id",
                            "    return provider_id",
                            "",
                            "def register(context):",
                            "    from .helper import provider_id",
                            "    context.provide_capability(",
                            "        provider_id=provider_id,",
                            "        capability_name='model.chat.infer',",
                            "        risk_class='low',",
                            "        handler=handle,",
                            "    )",
                            "",
                        ]
                    ),
                )
                (plugin_dir / "runtime_pkg" / "helper.py").write_text(
                    f"provider_id = '{provider_id}'\n",
                    encoding="utf-8",
                )
            one_path = write_manifest(
                one_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.lazy_one",
                entrypoint="runtime_pkg.entry:register",
                provides=("model.chat.infer",),
            )
            two_path = write_manifest(
                two_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.lazy_two",
                entrypoint="runtime_pkg.entry:register",
                provides=("model.chat.infer",),
            )
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                for manifest_path in (one_path, two_path):
                    install_enabled(lifecycle, manifest_path)
                    append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

            self.assertNotIn(str(one_dir), sys.path)
            self.assertNotIn(str(two_dir), sys.path)
            assert_no_plugin_origin_modules(
                ("runtime_pkg", "runtime_pkg.entry", "runtime_pkg.helper"),
                (one_dir, two_dir),
            )
            handler_results = {
                handler.provider_id: handler.handler(object())
                for handler in result.provider_handlers
            }
            assert_no_plugin_origin_modules(
                ("runtime_pkg", "runtime_pkg.entry", "runtime_pkg.helper"),
                (one_dir, two_dir),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.lazy_one.chat", "fixture.lazy_two.chat"),
        )
        self.assertEqual(
            {
                descriptor.provider_id: descriptor.provider_plugin_id
                for descriptor in result.active_capabilities.descriptors_for("model.chat.infer")
            },
            {
                "fixture.lazy_one.chat": "ai.branespace.fixture.lazy_one",
                "fixture.lazy_two.chat": "ai.branespace.fixture.lazy_two",
            },
        )
        self.assertEqual(
            handler_results,
            {
                "fixture.lazy_one.chat": "fixture.lazy_one.chat",
                "fixture.lazy_two.chat": "fixture.lazy_two.chat",
            },
        )
        self.assertEqual(
            {item.plugin_id: (item.state, item.provider_ids) for item in result.plugin_results},
            {
                "ai.branespace.fixture.lazy_one": (
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.lazy_one.chat",),
                ),
                "ai.branespace.fixture.lazy_two": (
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.lazy_two.chat",),
                ),
            },
        )

    def test_runtime_loading_duplicate_provider_ids_fail_only_involved_plugins(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_specs = (
                ("valid", "ai.branespace.fixture.valid", "fixture.valid.chat"),
                ("duplicate-a", "ai.branespace.fixture.duplicate_a", "fixture.duplicate.chat"),
                ("duplicate-b", "ai.branespace.fixture.duplicate_b", "fixture.duplicate.chat"),
            )
            manifest_paths = []
            for dir_name, plugin_id, provider_id in plugin_specs:
                plugin_dir = plugin_root / dir_name
                write_runtime_module(
                    plugin_dir,
                    "runtime",
                    "\n".join(
                        [
                            "def register(context):",
                            "    context.provide_capability(",
                            f"        provider_id='{provider_id}',",
                            "        capability_name='model.chat.infer',",
                            "        risk_class='low',",
                            "    )",
                            "",
                        ]
                    ),
                )
                manifest_paths.append(
                    write_manifest(
                        plugin_dir / "plugin.json",
                        plugin_id=plugin_id,
                        entrypoint="runtime:register",
                        provides=("model.chat.infer",),
                    )
                )
            initialize_selected_core(app_home)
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

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.valid.chat",),
        )
        self.assertEqual(
            {
                descriptor.provider_id: descriptor.provider_plugin_id
                for descriptor in result.active_capabilities.descriptors_for("model.chat.infer")
            },
            {"fixture.valid.chat": "ai.branespace.fixture.valid"},
        )
        results_by_plugin = {item.plugin_id: item for item in result.plugin_results}
        self.assertEqual(
            results_by_plugin["ai.branespace.fixture.valid"].state,
            PluginRuntimeLoadState.LOADED,
        )
        self.assertEqual(
            results_by_plugin["ai.branespace.fixture.valid"].provider_ids,
            ("fixture.valid.chat",),
        )
        for plugin_id in (
            "ai.branespace.fixture.duplicate_a",
            "ai.branespace.fixture.duplicate_b",
        ):
            plugin_result = results_by_plugin[plugin_id]
            self.assertEqual(
                plugin_result.state,
                PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
            )
            self.assertEqual(plugin_result.provider_ids, ())
            self.assertIn("provider is already registered", plugin_result.detail)
            self.assertIn("fixture.duplicate.chat", plugin_result.detail)

    def test_runtime_loading_same_plugin_duplicate_provider_ids_fail_that_plugin_only(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            valid_dir = plugin_root / "valid"
            duplicate_dir = plugin_root / "same-duplicate"
            write_runtime_module(
                valid_dir,
                "runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.valid.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_runtime_module(
                duplicate_dir,
                "runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    for _ in range(2):",
                        "        context.provide_capability(",
                        "            provider_id='fixture.same_duplicate.chat',",
                        "            capability_name='model.chat.infer',",
                        "            risk_class='low',",
                        "        )",
                        "",
                    ]
                ),
            )
            manifest_paths = (
                write_manifest(
                    valid_dir / "plugin.json",
                    plugin_id="ai.branespace.fixture.valid",
                    entrypoint="runtime:register",
                    provides=("model.chat.infer",),
                ),
                write_manifest(
                    duplicate_dir / "plugin.json",
                    plugin_id="ai.branespace.fixture.same_duplicate",
                    entrypoint="runtime:register",
                    provides=("model.chat.infer",),
                ),
            )
            initialize_selected_core(app_home)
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

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.valid.chat",),
        )
        results_by_plugin = {item.plugin_id: item for item in result.plugin_results}
        valid_result = results_by_plugin["ai.branespace.fixture.valid"]
        self.assertEqual(valid_result.state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(valid_result.provider_ids, ("fixture.valid.chat",))

        duplicate_result = results_by_plugin["ai.branespace.fixture.same_duplicate"]
        self.assertEqual(
            duplicate_result.state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertEqual(duplicate_result.provider_ids, ())
        self.assertIn("provider is already registered", duplicate_result.detail)
        self.assertIn("fixture.same_duplicate.chat", duplicate_result.detail)

    def test_runtime_loading_provider_id_collision_fails_only_descriptor_owner(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            valid_dir = plugin_root / "valid-collision"
            bad_dir = plugin_root / "bad-collision"
            valid_plugin_id = "ai.branespace.fixture.valid_collision"
            write_runtime_module(
                valid_dir,
                "runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.valid_collision.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_runtime_module(
                bad_dir,
                "runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        f"        provider_id='{valid_plugin_id}',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_paths = (
                write_manifest(
                    valid_dir / "plugin.json",
                    plugin_id=valid_plugin_id,
                    entrypoint="runtime:register",
                    provides=("model.chat.infer",),
                ),
                write_manifest(
                    bad_dir / "plugin.json",
                    plugin_id="ai.branespace.fixture.bad_collision",
                    entrypoint="runtime:register",
                    provides=("model.chat.infer",),
                ),
            )
            initialize_selected_core(app_home)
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

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.valid_collision.chat",),
        )
        active_provider_ids = {
            descriptor.provider_id
            for descriptor in result.active_capabilities.descriptors_for("model.chat.infer")
        }
        self.assertNotIn(valid_plugin_id, active_provider_ids)

        results_by_plugin = {item.plugin_id: item for item in result.plugin_results}
        valid_result = results_by_plugin[valid_plugin_id]
        self.assertEqual(valid_result.state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(valid_result.provider_ids, ("fixture.valid_collision.chat",))

        bad_result = results_by_plugin["ai.branespace.fixture.bad_collision"]
        self.assertEqual(
            bad_result.state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertEqual(bad_result.provider_ids, ())
        self.assertIn("provider id conflicts with active plugin", bad_result.detail)
        self.assertIn(valid_plugin_id, bad_result.detail)

    def test_runtime_loading_rejects_non_plugin_local_entrypoint_without_importing(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            external_dir = root / "external"
            external_dir.mkdir()
            import_marker = root / "external-imported"
            call_marker = root / "external-called"
            (external_dir / "external_runtime.py").write_text(
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"Path({str(import_marker)!r}).write_text('imported', encoding='utf-8')",
                        "",
                        "def register(context):",
                        f"    Path({str(call_marker)!r}).write_text('called', encoding='utf-8')",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.external_entrypoint",
                entrypoint="external_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            original_sys_path = tuple(sys.path)
            sys.path.insert(0, str(external_dir))
            try:
                result = load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(plugin_root,),
                )
            finally:
                sys.path[:] = original_sys_path

            self.assertFalse(import_marker.exists())
            self.assertFalse(call_marker.exists())

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, "ai.branespace.fixture.external_entrypoint")
        self.assertIs(plugin_result.state, PluginRuntimeLoadState.FAILED_IMPORT)
        self.assertEqual(plugin_result.provider_ids, ())
        self.assertIn("runtime entrypoint module", plugin_result.detail)
        self.assertEqual(
            plugin_result.detail,
            "runtime entrypoint module is absent from the activated plugin runtime.",
        )

    def test_runtime_loading_rejects_namespace_package_entrypoint_escape(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            plugin_runtime_dir = plugin_dir / "runtime_pkg"
            plugin_runtime_dir.mkdir(parents=True)
            (plugin_runtime_dir / "entry.py").write_text(
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.plugin_local_namespace.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            external_dir = root / "external"
            external_runtime_dir = external_dir / "runtime_pkg"
            external_runtime_dir.mkdir(parents=True)
            (external_runtime_dir / "__init__.py").write_text("", encoding="utf-8")
            import_marker = root / "external-namespace-imported"
            call_marker = root / "external-namespace-called"
            (external_runtime_dir / "entry.py").write_text(
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"Path({str(import_marker)!r}).write_text('imported', encoding='utf-8')",
                        "",
                        "def register(context):",
                        f"    Path({str(call_marker)!r}).write_text('called', encoding='utf-8')",
                        "    context.provide_capability(",
                        "        provider_id='fixture.external_namespace.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.namespace_escape",
                entrypoint="runtime_pkg.entry:register",
                provides=("model.chat.infer",),
            )
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            original_sys_path = tuple(sys.path)
            sys.path.insert(0, str(external_dir))
            try:
                result = load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(plugin_root,),
                )
            finally:
                sys.path[:] = original_sys_path

            self.assertFalse(import_marker.exists())
            self.assertFalse(call_marker.exists())

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, "ai.branespace.fixture.namespace_escape")
        self.assertIs(plugin_result.state, PluginRuntimeLoadState.FAILED_IMPORT)
        self.assertEqual(plugin_result.provider_ids, ())
        self.assertIn("runtime entrypoint module", plugin_result.detail)
        self.assertIn("expected plugin-local file", plugin_result.detail)

    def test_runtime_loading_rejects_symlinked_parent_package_init_escape(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            plugin_runtime_dir = plugin_dir / "runtime_pkg"
            plugin_runtime_dir.mkdir(parents=True)
            (plugin_runtime_dir / "entry.py").write_text(
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.symlink_parent.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            external_init_marker = root / "external-init-imported"
            external_init = root / "external_init.py"
            external_init.write_text(
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"Path({str(external_init_marker)!r}).write_text(",
                        "    'imported',",
                        "    encoding='utf-8',",
                        ")",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            try:
                (plugin_runtime_dir / "__init__.py").symlink_to(external_init)
            except (NotImplementedError, OSError) as exc:
                self.skipTest(f"symlink creation is unavailable: {exc}")

            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.symlink_parent_escape",
                entrypoint="runtime_pkg.entry:register",
                provides=("model.chat.infer",),
            )
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

            self.assertFalse(external_init_marker.exists())

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(
            plugin_result.plugin_id,
            "ai.branespace.fixture.symlink_parent_escape",
        )
        self.assertIs(plugin_result.state, PluginRuntimeLoadState.FAILED_IMPORT)
        self.assertEqual(plugin_result.provider_ids, ())
        self.assertIn("parent package", plugin_result.detail)
        self.assertIn("plugin-local package", plugin_result.detail)

    def test_runtime_loading_reports_import_failure_without_active_provider(self) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "broken"
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.broken",
                entrypoint="missing_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_IMPORT)
