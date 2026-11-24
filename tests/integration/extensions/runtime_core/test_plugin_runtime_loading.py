from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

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
    install_enabled,
    load_manifest,
    single_activated_plugin_runtime,
    write_manifest,
    write_runtime_module,
)


class PluginRuntimeLoadingTests(unittest.TestCase):
    def test_activated_plugin_fixture_closes_sqlite_on_assertion_failure(self) -> None:
        connect = sqlite3.connect
        opened = []

        def record_connection(*args, **kwargs):
            connection = connect(*args, **kwargs)
            opened.append(connection)
            self.addCleanup(connection.close)
            return connection

        with (
            patch.object(sqlite3, "connect", record_connection),
            self.assertRaisesRegex(AssertionError, "interrupted fixture"),
            single_activated_plugin_runtime(
                runtime_source="def register(context): pass\n", provides=()
            ) as runtime,
        ):
            self.fail("interrupted fixture")

        self.assertTrue(runtime.plugin_results)
        self.assertTrue(opened)
        for connection in opened:
            with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed database"):
                connection.cursor().close()

    def test_remote_catalog_caller_is_inert_and_requires_current_activation(self) -> None:
        from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
        from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
        from tools.repository.repository_paths import REPOSITORY_ROOT

        caller_id = "ai.branespace.core.remote_tool_catalog_caller"
        steward_id = "ai.branespace.core.tools"
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / "home")
            plugin_root = root / "plugins"
            paths = {}
            for name in ("core.tools", "core.remote_tool_catalog_caller"):
                path = plugin_root / name / "plugin.json"
                path.parent.mkdir(parents=True)
                path.write_bytes((REPOSITORY_ROOT / "plugins" / name / "plugin.json").read_bytes())
                paths[name] = path
            caller_path = paths["core.remote_tool_catalog_caller"]
            manifest = load_manifest(caller_path)
            self.assertEqual(manifest.entrypoints, {})
            self.assertEqual(manifest.capabilities.requires, ("mcp.catalog.read",))
            self.assertEqual(manifest.capabilities.provides, ())
            self.assertEqual(manifest.capabilities.contracts, ())
            (requirement,) = manifest.capabilities.contract_requirements
            (reference,) = requirement.accepts
            self.assertEqual(requirement.name, "mcp.catalog.read")
            self.assertEqual(reference.steward_plugin_id, steward_id)
            self.assertEqual(reference.contract_id, "mcp.catalog.read.v1")
            self.assertEqual(
                reference.contract_digest,
                "sha256:0efca1873d7576b60d48c596e94d5aa4dddae99cde9d8e9ef401c7341f45bff7",
            )
            initialize_selected_core(app_home)

            def reload():
                return load_plugin_runtime_providers(
                    home=app_home, plugin_source_roots=(plugin_root,)
                )

            with reload() as uninstalled:
                self.assertFalse(uninstalled.active_capabilities.has_plugin(caller_id))
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                install_enabled(lifecycle, caller_path)
                with reload() as enabled:
                    self.assertFalse(enabled.active_capabilities.has_plugin(caller_id))
                events = SQLiteEventStore(connection)
                append_activation_success(events, caller_path, manifest)

            with reload() as active:
                self.assertTrue(active.active_capabilities.has_plugin(caller_id))
                self.assertEqual(
                    active.active_capabilities.required_by_plugin(caller_id), ("mcp.catalog.read",)
                )
                self.assertFalse(
                    active.active_capabilities.plugin_requires(caller_id, "mcp.tool.invoke")
                )
                self.assertEqual(active.provider_handlers, ())
            with closing(connect_database(database_path(app_home))) as connection:
                events_before = SQLiteEventStore(connection).list_events()
                SQLitePluginLifecycleStore(connection).update_state(
                    plugin_id=caller_id, state=PluginLifecycleState.DISABLED
                )
            with reload() as disabled:
                self.assertFalse(disabled.active_capabilities.has_plugin(caller_id))
            self.assertEqual(
                paths["core.tools"].read_bytes(),
                (REPOSITORY_ROOT / "plugins/core.tools/plugin.json").read_bytes(),
            )
            with closing(connect_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteEventStore(connection).list_events(), events_before)
                SQLitePluginLifecycleStore(connection).update_state(
                    plugin_id=caller_id, state=PluginLifecycleState.ENABLED
                )
            changed = json.loads(caller_path.read_text())
            changed["version"] = "0.1.1"
            caller_path.write_text(json.dumps(changed))
            with reload() as stale:
                self.assertFalse(stale.active_capabilities.has_plugin(caller_id))
            self.assertEqual(
                paths["core.tools"].read_bytes(),
                (REPOSITORY_ROOT / "plugins/core.tools/plugin.json").read_bytes(),
            )

    def test_runtime_loading_stages_provider_handler_without_invoking_it(self) -> None:
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadState

        with single_activated_plugin_runtime(
            runtime_source="\n".join(
                [
                    "def handle(*args, **kwargs):",
                    "    raise AssertionError('provider handler must not be invoked')",
                    "",
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='low',",
                    "        handler=handle,",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="low",
        ) as result:
            self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(result.provider_handler_count, 1)
            self.assertEqual(
                tuple(handler.provider_id for handler in result.provider_handlers),
                ("fixture.chat.default",),
            )
            self.assertEqual(
                result.plugin_results[0].provider_handler_ids,
                ("fixture.chat.default",),
            )

    def test_runtime_loading_carries_model_inference_authority_declarations(self) -> None:
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadState

        with single_activated_plugin_runtime(
            plugin_id="ai.branespace.fixture.scoped_model_provider",
            runtime_source="\n".join(
                [
                    "def handle(request, context):",
                    "    raise AssertionError('provider handler must not be invoked')",
                    "",
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='ai.branespace.fixture.scoped_model_provider.default',",
                    "        capability_name='model.infer',",
                    "        risk_class='high',",
                    "        handler=handle,",
                    "    )",
                    "    context.declare_model_inference_authority(",
                    "        provider_id='ai.branespace.fixture.scoped_model_provider.default',",
                    "        provider_class='cloud_api',",
                    "        data_egress_class='external_provider',",
                    "        connection_type_id='ai.branespace.provider.openai.connection.account',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.infer",),
            risk_class="high",
        ) as result:
            self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(len(result.model_inference_authorities), 1)
            self.assertEqual(
                result.model_inference_authorities[0].provider_plugin_id,
                "ai.branespace.fixture.scoped_model_provider",
            )
            self.assertEqual(result.model_inference_authorities[0].provider_class, "cloud_api")

    def test_runtime_loading_rejects_model_provider_without_authority(self) -> None:
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadState

        with single_activated_plugin_runtime(
            plugin_id="ai.branespace.fixture.unscoped_model_provider",
            runtime_source="\n".join(
                [
                    "def handle(request):",
                    "    return {'schema_version': 1, 'output': []}",
                    "",
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='ai.branespace.fixture.unscoped_model_provider.default',",
                    "        capability_name='model.infer',",
                    "        risk_class='high',",
                    "        handler=handle,",
                    "    )",
                    "",
                ]
            ),
            provides=("model.infer",),
            risk_class="high",
        ) as result:
            self.assertEqual(
                result.plugin_results[0].state,
                PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
            )
            self.assertEqual(result.active_capabilities.providers_for("model.infer"), ())
            self.assertEqual(result.provider_handlers, ())
            self.assertIn(
                "lacks a model inference authority declaration",
                result.plugin_results[0].detail,
            )

    def test_runtime_loading_rejects_unsupported_model_authority_values(self) -> None:
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadState

        with single_activated_plugin_runtime(
            plugin_id="ai.branespace.fixture.invalid_model_authority",
            runtime_source="\n".join(
                [
                    "def handle(request):",
                    "    return {'schema_version': 1, 'output': []}",
                    "",
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='ai.branespace.fixture.invalid_model_authority.default',",
                    "        capability_name='model.infer',",
                    "        risk_class='high',",
                    "        handler=handle,",
                    "    )",
                    "    context.declare_model_inference_authority(",
                    "        provider_id='ai.branespace.fixture.invalid_model_authority.default',",
                    "        provider_class='unsupported',",
                    "        data_egress_class='none',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.infer",),
            risk_class="high",
        ) as result:
            self.assertEqual(
                result.plugin_results[0].state,
                PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
            )
            self.assertEqual(result.active_capabilities.providers_for("model.infer"), ())
            self.assertEqual(result.provider_handlers, ())
            self.assertIn("provider_class is unsupported", result.plugin_results[0].detail)

    def test_runtime_loading_keeps_handlerless_provider_active(self) -> None:
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadState

        with single_activated_plugin_runtime(
            runtime_source="\n".join(
                [
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='low',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="low",
        ) as result:
            self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(result.provider_handler_count, 0)
            self.assertEqual(result.provider_handlers, ())
            self.assertEqual(result.plugin_results[0].provider_handler_ids, ())

    def test_runtime_loading_rejects_provider_for_undeclared_capability(self) -> None:
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadState

        with single_activated_plugin_runtime(
            runtime_source="\n".join(
                [
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.bad.default',",
                    "        capability_name='model.embedding.create',",
                    "        risk_class='low',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
        ) as result:
            self.assertEqual(result.active_capabilities.providers_for("model.embedding.create"), ())
            self.assertEqual(
                result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION
            )
            self.assertIn("not declared by activated plugin", result.plugin_results[0].detail)

    def test_runtime_loading_rejects_provider_risk_downgrade(self) -> None:
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadState

        with single_activated_plugin_runtime(
            runtime_source="\n".join(
                [
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='low',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="high",
        ) as result:
            self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
            self.assertEqual(
                result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION
            )
            self.assertIn(
                "risk class does not match activated declaration", result.plugin_results[0].detail
            )

    def test_runtime_loading_rejects_provider_for_different_plugin_id(self) -> None:
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadState

        with single_activated_plugin_runtime(
            runtime_source="\n".join(
                [
                    "from branespace.kernel.services.capabilities.registry import (",
                    "    ActiveCapabilityProviderDescriptor,",
                    ")",
                    "",
                    "def register(context):",
                    "    context._provider_descriptors.append(",
                    "        ActiveCapabilityProviderDescriptor(",
                    "            provider_id='fixture.wrong_plugin.chat',",
                    "            provider_plugin_id='other.plugin',",
                    "            capability_name='model.chat.infer',",
                    "            risk_class='low',",
                    "        )",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="low",
        ) as result:
            self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
            self.assertEqual(
                result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION
            )
            self.assertIn(
                "provider plugin id does not match loaded plugin",
                result.plugin_results[0].detail,
            )

    def test_runtime_loading_rejects_provider_handler_without_matching_provider(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadState

        with single_activated_plugin_runtime(
            runtime_source="\n".join(
                [
                    "from branespace.app.services.extensions.runtime import ProviderHandlerReference",
                    "",
                    "def handle(*args, **kwargs):",
                    "    raise AssertionError('provider handler must not be invoked')",
                    "",
                    "def register(context):",
                    "    context._provider_handlers.append(",
                    "        ProviderHandlerReference(",
                    "            provider_id='fixture.missing.chat',",
                    "            provider_plugin_id='ai.branespace.fixture.activated',",
                    "            capability_name='model.chat.infer',",
                    "            handler=handle,",
                    "        )",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="low",
        ) as result:
            self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
            self.assertEqual(result.provider_handlers, ())
            self.assertEqual(
                result.plugin_results[0].state,
                PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
            )
            self.assertIn(
                "provider handler has no matching provider descriptor",
                result.plugin_results[0].detail,
            )

    def test_runtime_loading_rejects_provider_handler_capability_mismatch(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadState

        with single_activated_plugin_runtime(
            runtime_source="\n".join(
                [
                    "from branespace.app.services.extensions.runtime import ProviderHandlerReference",
                    "",
                    "def handle(*args, **kwargs):",
                    "    raise AssertionError('provider handler must not be invoked')",
                    "",
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='low',",
                    "    )",
                    "    context._provider_handlers.append(",
                    "        ProviderHandlerReference(",
                    "            provider_id='fixture.chat.default',",
                    "            provider_plugin_id='ai.branespace.fixture.activated',",
                    "            capability_name='model.embedding.create',",
                    "            handler=handle,",
                    "        )",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="low",
        ) as result:
            self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
            self.assertEqual(result.provider_handlers, ())
            self.assertEqual(
                result.plugin_results[0].state,
                PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
            )
            self.assertIn(
                "provider handler capability does not match provider descriptor",
                result.plugin_results[0].detail,
            )

    def test_runtime_loading_rejects_duplicate_provider_handlers(self) -> None:
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadState

        with single_activated_plugin_runtime(
            runtime_source="\n".join(
                [
                    "from branespace.app.services.extensions.runtime import ProviderHandlerReference",
                    "",
                    "def handle_one(*args, **kwargs):",
                    "    raise AssertionError('provider handler must not be invoked')",
                    "",
                    "def handle_two(*args, **kwargs):",
                    "    raise AssertionError('provider handler must not be invoked')",
                    "",
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='low',",
                    "        handler=handle_one,",
                    "    )",
                    "    context._provider_handlers.append(",
                    "        ProviderHandlerReference(",
                    "            provider_id='fixture.chat.default',",
                    "            provider_plugin_id='ai.branespace.fixture.activated',",
                    "            capability_name='model.chat.infer',",
                    "            handler=handle_two,",
                    "        )",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="low",
        ) as result:
            self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
            self.assertEqual(result.provider_handlers, ())
            self.assertEqual(
                result.plugin_results[0].state,
                PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
            )
            self.assertIn("provider handler is already registered", result.plugin_results[0].detail)

    def test_runtime_loading_registers_active_caller_requirements_from_activation(self) -> None:
        with single_activated_plugin_runtime(
            runtime_source="def register(context):\n    return None\n",
            provides=(),
            requires=("model.chat.infer",),
        ) as result:
            self.assertTrue(
                result.active_capabilities.plugin_requires(
                    "ai.branespace.fixture.activated",
                    "model.chat.infer",
                )
            )
            self.assertEqual(
                result.active_capabilities.required_by("model.chat.infer"),
                ("ai.branespace.fixture.activated",),
            )

    def test_runtime_loading_skips_source_plugin_that_is_not_activated(self) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            initialize_selected_core(app_home)
            write_runtime_module(
                plugin_root / "source-only",
                "source_only_runtime",
                "raise AssertionError('source-only runtime imported')\n",
            )
            write_manifest(
                plugin_root / "source-only" / "plugin.json",
                plugin_id="ai.branespace.fixture.source_only",
                entrypoint="source_only_runtime:register",
                provides=("model.chat.infer",),
            )

            with load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            ) as result:
                self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
                self.assertEqual(
                    [(item.plugin_id, item.state) for item in result.plugin_results],
                    [
                        (
                            "ai.branespace.fixture.source_only",
                            PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                        )
                    ],
                )

    def test_runtime_loading_rejects_missing_home_without_importing_plugins(self) -> None:
        from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_root = root / "plugins"
            import_marker = root / "runtime-imported"
            write_runtime_module(
                plugin_root / "source",
                "missing_db_runtime",
                "from pathlib import Path\n"
                f"Path({str(import_marker)!r}).touch()\n"
                "def register(context):\n"
                "    pass\n",
            )
            write_manifest(
                plugin_root / "source" / "plugin.json",
                plugin_id="ai.branespace.fixture.source",
                entrypoint="missing_db_runtime:register",
            )

            with self.assertRaises(CoreStorageUnavailable):
                load_plugin_runtime_providers(home=app_home, plugin_source_roots=(plugin_root,))
            self.assertFalse(import_marker.exists())
            self.assertFalse(app_home.exists())

    def test_runtime_loading_skips_activated_plugin_without_python_entrypoint(self) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            manifest_path = write_manifest(
                plugin_root / "contract-only" / "plugin.json",
                plugin_id="ai.branespace.fixture.contract_only",
                entrypoint=None,
                provides=("model.chat.infer",),
            )
            manifest = load_manifest(manifest_path)
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                install_enabled(SQLitePluginLifecycleStore(connection), manifest_path)
                append_activation_success(
                    SQLiteEventStore(connection),
                    manifest_path,
                    manifest,
                )

            with load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            ) as result:
                self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
                self.assertEqual(len(result.plugin_results), 1)
                plugin_result = result.plugin_results[0]
                self.assertEqual(plugin_result.plugin_id, "ai.branespace.fixture.contract_only")
                self.assertIs(
                    plugin_result.state,
                    PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
                )
                self.assertEqual(
                    plugin_result.detail,
                    "activated plugin has no python runtime entrypoint",
                )

    def test_runtime_loading_imports_only_currently_activated_plugin_runtime(self) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            activated_dir = plugin_root / "activated"
            source_only_dir = plugin_root / "source-only"
            write_runtime_module(
                activated_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.chat.default',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_runtime_module(
                source_only_dir,
                "source_only_runtime",
                "raise AssertionError('source-only runtime imported')\n",
            )
            activated_path = write_manifest(
                activated_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                entrypoint="activated_runtime:register",
                provides=("model.chat.infer",),
            )
            write_manifest(
                source_only_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.source_only",
                entrypoint="source_only_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, activated_path)
                append_activation_success(events, activated_path, load_manifest(activated_path))

            with load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            ) as result:
                self.assertEqual(
                    result.active_capabilities.providers_for("model.chat.infer"),
                    ("fixture.chat.default",),
                )
                self.assertEqual(
                    [
                        (item.plugin_id, item.state, item.provider_ids)
                        for item in result.plugin_results
                    ],
                    [
                        (
                            "ai.branespace.fixture.activated",
                            PluginRuntimeLoadState.LOADED,
                            ("fixture.chat.default",),
                        ),
                        (
                            "ai.branespace.fixture.source_only",
                            PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                            (),
                        ),
                    ],
                )

    def test_host_include_set_filters_activated_plugin_before_runtime_import(self) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
            runtime_inspection_from_loading_result,
        )

        selected_plugin_id = "ai.branespace.fixture.selected"
        outside_plugin_id = "ai.branespace.fixture.outside"
        declaration_id = "ai.branespace.fixture.declaration"
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            selected_dir = plugin_root / "selected"
            outside_dir = plugin_root / "outside"
            outside_import_marker = root / "outside-imported"
            write_runtime_module(
                selected_dir,
                "selected_runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.selected.default',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_runtime_module(
                outside_dir,
                "outside_runtime",
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"Path({str(outside_import_marker)!r}).write_text('imported')",
                        "",
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.outside.default',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            selected_path = write_manifest(
                selected_dir / "plugin.json",
                plugin_id=selected_plugin_id,
                entrypoint="selected_runtime:register",
                provides=("model.chat.infer",),
            )
            outside_path = write_manifest(
                outside_dir / "plugin.json",
                plugin_id=outside_plugin_id,
                entrypoint="outside_runtime:register",
                provides=("model.chat.infer",),
            )
            declaration_path = write_manifest(
                plugin_root / "declaration/plugin.json", plugin_id=declaration_id, entrypoint=None
            )
            write_manifest(
                plugin_root / "unused/plugin.json",
                plugin_id="ai.branespace.fixture.unused",
                entrypoint=None,
            )
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                for manifest_path in (selected_path, outside_path, declaration_path):
                    install_enabled(lifecycle, manifest_path)
                    append_activation_success(
                        events,
                        manifest_path,
                        load_manifest(manifest_path),
                    )

            with load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
                included_plugin_ids=(selected_plugin_id,),
            ) as result:
                inspection = runtime_inspection_from_loading_result(
                    result, source_roots=(plugin_root,)
                )
                self.assertFalse(outside_import_marker.exists())

                self.assertCountEqual(
                    [(item.plugin_id, item.state) for item in inspection.plugin_results],
                    [
                        (selected_plugin_id, PluginRuntimeLoadState.LOADED),
                        (declaration_id, PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT),
                    ],
                )
                self.assertCountEqual(
                    [item.plugin_id for item in inspection.activated_plugins],
                    [selected_plugin_id, declaration_id],
                )
                self.assertEqual(inspection.skipped_no_runtime_entrypoint_count, 1)
                self.assertEqual(inspection.activated_plugin_count, 2)
                self.assertFalse(result.active_capabilities.has_plugin(declaration_id))
                self.assertEqual(
                    [(item.plugin_id, item.state) for item in result.plugin_results],
                    [(selected_plugin_id, PluginRuntimeLoadState.LOADED)],
                )
                self.assertEqual(
                    tuple(identity.plugin_id for identity in result.activated_manifest_digests),
                    (selected_plugin_id,),
                )
                self.assertTrue(result.active_capabilities.has_plugin(selected_plugin_id))
                self.assertFalse(result.active_capabilities.has_plugin(outside_plugin_id))
                self.assertEqual(
                    result.active_capabilities.providers_for("model.chat.infer"),
                    ("fixture.selected.default",),
                )

    def test_inspect_plugin_runtime_loading_loads_and_reports_active_providers(self) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            inspect_plugin_runtime_loading,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            runtime_source = "\n".join(
                [
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='medium',",
                    "    )",
                    "",
                ]
            )
            write_runtime_module(plugin_dir, "activated_runtime", runtime_source)
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                entrypoint="activated_runtime:register",
                provides=("model.chat.infer",),
                risk_class="medium",
            )
            write_manifest(
                plugin_root / "source-only" / "plugin.json",
                plugin_id="ai.branespace.fixture.source_only",
                entrypoint="source_only_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            inspection = inspect_plugin_runtime_loading(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(inspection.source_roots, (plugin_root,))
        self.assertEqual(inspection.source_error_count, 0)
        self.assertEqual(inspection.source_conflict_count, 0)
        self.assertIsNone(inspection.lifecycle_error)
        self.assertIsNone(inspection.activation_error)
        self.assertEqual(inspection.loaded_plugin_count, 1)
        self.assertEqual(inspection.skipped_not_activated_count, 1)
        self.assertEqual(inspection.active_provider_count, 1)
        self.assertEqual(
            [(result.plugin_id, result.state) for result in inspection.plugin_results],
            [
                (
                    "ai.branespace.fixture.activated",
                    PluginRuntimeLoadState.LOADED,
                ),
                (
                    "ai.branespace.fixture.source_only",
                    PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                ),
            ],
        )
        self.assertEqual(
            [
                (
                    provider.provider_id,
                    provider.provider_plugin_id,
                    provider.capability_name,
                    provider.risk_class,
                )
                for provider in inspection.active_providers
            ],
            [
                (
                    "fixture.chat.default",
                    "ai.branespace.fixture.activated",
                    "model.chat.infer",
                    "medium",
                )
            ],
        )
