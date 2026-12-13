from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
)
from branespace.app.services.models.inference import (
    MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
    MODEL_INFER_PRIMARY_PROVIDER_ROLE,
    ModelInferenceDownstreamProviderRequirementDeclaration,
    inspect_model_inference_downstream_binding,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.substrate.home import (
    initialized_home,
    pinned_sqlite_provider,
    sqlite_storage_provider,
)

COMPOSITE_PLUGIN_ID = "ai.branespace.fixture.agentic_engine_runtime"
COMPOSITE_PROVIDER_ID = "ai.branespace.fixture.agentic_engine_runtime.model_infer"
DOWNSTREAM_PLUGIN_ID = "ai.branespace.fixture.downstream_model_runtime"
DOWNSTREAM_PROVIDER_ID = "ai.branespace.fixture.downstream_model_runtime.default"
SECOND_DOWNSTREAM_PLUGIN_ID = "ai.branespace.fixture.second_model_runtime"
SECOND_DOWNSTREAM_PROVIDER_ID = "ai.branespace.fixture.second_model_runtime.default"


class ModelInferenceDownstreamBindingInspectionTests(unittest.TestCase):
    def test_missing_database_reports_unavailable_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_model_inference_downstream_binding(
                home=app_home,
                storage_provider=sqlite_storage_provider(app_home),
                primary_provider_id=COMPOSITE_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_PROVIDER_ID,
                plugin_source_roots=(Path(tmpdir) / "plugins",),
            )

            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(result.database_error, "Model binding storage is unavailable.")
            self.assertIsNone(result.runtime_lifecycle_error)
            self.assertIsNone(result.runtime_activation_error)
            self.assertEqual(result.runtime_failed_import_count, 0)
            self.assertEqual(result.runtime_failed_entrypoint_count, 0)
            self.assertEqual(result.runtime_failed_provider_validation_count, 0)
            self.assertEqual(result.source_error_count, 0)
            self.assertEqual(result.source_conflict_count, 0)
            self.assertFalse(result.binding_available)
            self.assertIsNone(result.plan_state)
            self.assertIsNone(result.reason)
            self.assertIsNone(result.downstream_required)
            self.assertIsNone(result.primary)
            self.assertIsNone(result.downstream)
            self.assertIsNone(result.binding_context)
            self.assertEqual(result.binding_count, 0)
            self.assertEqual(result.bindings, ())
            self.assertFalse(database_path(result.app_home).exists())

    def test_caller_supplied_requirement_is_rejected_before_runtime_loading(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            before_events = event_types(app_home)

            result = inspect_model_inference_downstream_binding(
                home=app_home,
                storage_provider=pinned_sqlite_provider(app_home),
                primary_provider_id=COMPOSITE_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_PROVIDER_ID,
                plugin_source_roots=(root / "missing-plugins",),
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=COMPOSITE_PROVIDER_ID,
                    ),
                ),
            )
            after_events = event_types(app_home)

        self.assertFalse(result.binding_available)
        self.assertEqual(result.plan_state, "blocked")
        self.assertEqual(
            result.reason,
            "caller-supplied downstream requirement declarations are not authoritative.",
        )
        self.assertEqual(result.runtime_failed_import_count, 0)
        self.assertEqual(result.source_error_count, 0)
        self.assertEqual(after_events, before_events)

    def test_explicit_runtime_primary_and_downstream_bindings_return_ready_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_model_provider_fixture(
                plugin_source_root,
                COMPOSITE_PLUGIN_ID,
                COMPOSITE_PROVIDER_ID,
                composite=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                DOWNSTREAM_PLUGIN_ID,
                DOWNSTREAM_PROVIDER_ID,
            )
            install_enable_activate_plugin(app_home, COMPOSITE_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, DOWNSTREAM_PLUGIN_ID, plugin_source_root)

            result = inspect_model_inference_downstream_binding(
                home=app_home,
                storage_provider=pinned_sqlite_provider(app_home),
                primary_provider_id=COMPOSITE_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertTrue(result.binding_available)
        self.assertEqual(result.plan_state, "ready")
        self.assertEqual(result.reason, "model inference downstream binding plan is ready.")
        self.assertTrue(result.downstream_required)
        self.assertEqual(result.binding_count, 2)
        self.assertIsNotNone(result.primary)
        self.assertIsNotNone(result.downstream)
        self.assertEqual(result.primary.role, MODEL_INFER_PRIMARY_PROVIDER_ROLE)
        self.assertEqual(result.primary.binding_state, "selected")
        self.assertEqual(result.primary.selected_provider_id, COMPOSITE_PROVIDER_ID)
        self.assertEqual(result.primary.selected_provider_plugin_id, COMPOSITE_PLUGIN_ID)
        self.assertEqual(result.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(result.downstream.binding_state, "selected")
        self.assertEqual(result.downstream.selected_provider_id, DOWNSTREAM_PROVIDER_ID)
        self.assertEqual(result.downstream.selected_provider_plugin_id, DOWNSTREAM_PLUGIN_ID)
        self.assertIsNotNone(result.binding_context)
        assert result.binding_context is not None
        self.assertTrue(result.binding_context.downstream_required)
        self.assertEqual(result.binding_context.binding_count, 2)
        self.assertEqual(result.binding_context.primary.provider_id, COMPOSITE_PROVIDER_ID)
        self.assertIsNotNone(result.binding_context.downstream)
        assert result.binding_context.downstream is not None
        self.assertEqual(
            result.binding_context.downstream.provider_id,
            DOWNSTREAM_PROVIDER_ID,
        )

    def test_implicit_runtime_downstream_binding_reports_distinct_ambiguity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_model_provider_fixture(
                plugin_source_root,
                COMPOSITE_PLUGIN_ID,
                COMPOSITE_PROVIDER_ID,
                composite=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                DOWNSTREAM_PLUGIN_ID,
                DOWNSTREAM_PROVIDER_ID,
            )
            write_model_provider_fixture(
                plugin_source_root,
                SECOND_DOWNSTREAM_PLUGIN_ID,
                SECOND_DOWNSTREAM_PROVIDER_ID,
            )
            install_enable_activate_plugin(app_home, COMPOSITE_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, DOWNSTREAM_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                SECOND_DOWNSTREAM_PLUGIN_ID,
                plugin_source_root,
            )

            result = inspect_model_inference_downstream_binding(
                home=app_home,
                storage_provider=pinned_sqlite_provider(app_home),
                primary_provider_id=COMPOSITE_PROVIDER_ID,
                downstream_provider_id=None,
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertEqual(result.plan_state, "blocked")
        self.assertTrue(result.downstream_required)
        self.assertEqual(
            result.reason,
            "required downstream provider must be selected explicitly by the host.",
        )
        self.assertIsNotNone(result.downstream)
        self.assertEqual(result.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(result.downstream.binding_state, "missing_explicit")
        self.assertEqual(result.downstream.provider_count, 2)
        self.assertIsNone(result.downstream.selected_provider_id)
        self.assertEqual(
            tuple(provider.provider_id for provider in result.downstream.providers),
            (
                DOWNSTREAM_PROVIDER_ID,
                SECOND_DOWNSTREAM_PROVIDER_ID,
            ),
        )
        self.assertIsNone(result.binding_context)

    def test_runtime_primary_without_downstream_requirement_omits_downstream_role(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_model_provider_fixture(
                plugin_source_root,
                COMPOSITE_PLUGIN_ID,
                COMPOSITE_PROVIDER_ID,
                composite=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                DOWNSTREAM_PLUGIN_ID,
                DOWNSTREAM_PROVIDER_ID,
            )
            install_enable_activate_plugin(app_home, COMPOSITE_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, DOWNSTREAM_PLUGIN_ID, plugin_source_root)

            result = inspect_model_inference_downstream_binding(
                home=app_home,
                storage_provider=pinned_sqlite_provider(app_home),
                primary_provider_id=DOWNSTREAM_PROVIDER_ID,
                downstream_provider_id=None,
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertTrue(result.binding_available)
        self.assertEqual(result.plan_state, "ready")
        self.assertEqual(result.reason, "model inference provider binding plan is ready.")
        self.assertFalse(result.downstream_required)
        self.assertIsNotNone(result.primary)
        self.assertIsNotNone(result.downstream)
        self.assertEqual(result.primary.selected_provider_id, DOWNSTREAM_PROVIDER_ID)
        self.assertEqual(result.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(result.downstream.binding_state, "omitted")
        self.assertFalse(result.downstream.required)
        self.assertEqual(
            result.downstream.reason,
            "primary provider did not declare downstream model inference requirement.",
        )
        self.assertIsNone(result.downstream.selected_provider_id)
        self.assertIsNotNone(result.binding_context)
        assert result.binding_context is not None
        self.assertFalse(result.binding_context.downstream_required)
        self.assertEqual(result.binding_context.binding_count, 1)
        self.assertEqual(result.binding_context.primary.provider_id, DOWNSTREAM_PROVIDER_ID)
        self.assertIsNone(result.binding_context.downstream)

    def test_runtime_undeclared_downstream_binding_is_rejected_without_selection(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_model_provider_fixture(
                plugin_source_root,
                COMPOSITE_PLUGIN_ID,
                COMPOSITE_PROVIDER_ID,
                composite=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                DOWNSTREAM_PLUGIN_ID,
                DOWNSTREAM_PROVIDER_ID,
            )
            install_enable_activate_plugin(app_home, COMPOSITE_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, DOWNSTREAM_PLUGIN_ID, plugin_source_root)

            result = inspect_model_inference_downstream_binding(
                home=app_home,
                storage_provider=pinned_sqlite_provider(app_home),
                primary_provider_id=DOWNSTREAM_PROVIDER_ID,
                downstream_provider_id=COMPOSITE_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertTrue(result.binding_available)
        self.assertEqual(result.plan_state, "blocked")
        self.assertEqual(
            result.reason,
            "downstream provider binding is not declared for primary provider.",
        )
        self.assertFalse(result.downstream_required)
        self.assertIsNotNone(result.downstream)
        self.assertEqual(result.downstream.binding_state, "undeclared")
        self.assertEqual(result.downstream.requested_provider_id, COMPOSITE_PROVIDER_ID)
        self.assertIsNone(result.downstream.selected_provider_id)
        self.assertIsNone(result.binding_context)

    def test_inspection_appends_no_events_and_changes_no_lifecycle_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_model_provider_fixture(
                plugin_source_root,
                COMPOSITE_PLUGIN_ID,
                COMPOSITE_PROVIDER_ID,
                composite=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                DOWNSTREAM_PLUGIN_ID,
                DOWNSTREAM_PROVIDER_ID,
            )
            install_enable_activate_plugin(app_home, COMPOSITE_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, DOWNSTREAM_PLUGIN_ID, plugin_source_root)
            before_events = event_types(app_home)
            before_lifecycle = lifecycle_states(app_home)

            inspect_model_inference_downstream_binding(
                home=app_home,
                storage_provider=pinned_sqlite_provider(app_home),
                primary_provider_id=COMPOSITE_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(event_types(app_home), before_events)
            self.assertEqual(lifecycle_states(app_home), before_lifecycle)


def install_enable_activate_plugin(
    app_home: Path,
    plugin_id: str,
    plugin_source_root: Path,
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(plugin_source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(plugin_source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def write_model_provider_fixture(
    source_root: Path,
    plugin_id: str,
    provider_id: str,
    *,
    composite: bool = False,
) -> Path:
    module_name = plugin_id.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    plugin_dir.mkdir(parents=True)
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        requires_model_infer=composite,
    )
    handler_lines = ()
    provider_handler_lines = ()
    authority_lines = (
        "    context.declare_model_inference_authority(",
        f"        provider_id={provider_id!r},",
        "        provider_class='deterministic_test',",
        "        data_egress_class='none',",
        "        connection_type_id=None,",
        "    )",
    )
    requirement_lines = ()
    if composite:
        handler_lines = (
            "",
            "",
            "def handle(_request, _context):",
            "    return {}",
        )
        provider_handler_lines = ("        handler=handle,",)
        authority_lines = (
            "    context.declare_model_inference_authority(",
            f"        provider_id={provider_id!r},",
            "        provider_class='composite_model',",
            "        data_egress_class='delegated',",
            "        connection_type_id=None,",
            "    )",
        )
        requirement_lines = (
            "    context.declare_model_inference_downstream_requirement(",
            f"        provider_id={provider_id!r},",
            "        execution_profile="
            f"{MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE!r},",
            "    )",
        )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                *handler_lines,
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={provider_id!r},",
                f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
                "        risk_class='high',",
                *provider_handler_lines,
                "    )",
                *authority_lines,
                *requirement_lines,
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_manifest(
    plugin_dir: Path,
    *,
    plugin_id: str,
    entrypoint: str,
    requires_model_infer: bool,
) -> None:
    manifest = {
        "id": plugin_id,
        "name": plugin_id.rsplit(".", 1)[-1].replace("_", " ").title(),
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {"python": entrypoint},
        "capabilities": {
            "provides": [{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
            "requires": ([MODEL_INFER_CAPABILITY_NAME] if requires_model_infer else []),
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )


def event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


def lifecycle_states(app_home: Path) -> tuple[tuple[str, str], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            (record.plugin_id, record.state.value)
            for record in SQLitePluginLifecycleStore(connection).list_records()
        )


if __name__ == "__main__":
    unittest.main()
