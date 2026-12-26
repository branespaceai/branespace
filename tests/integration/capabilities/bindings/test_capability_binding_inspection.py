from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage import selection
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.capabilities.bindings import inspect_capability_bindings
from branespace.app.services.governance.capabilities.bindings import queries as binding_queries
from branespace.bootstrap.home.paths import ensure_home, resolve_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.capabilities.capability_binding import (
    CapabilityRoleBindingRequirement,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.support.conversations.selected import (
    PostgreSQLProvenanceFixture,
    SQLiteProvenanceFixture,
)

CONTEXT_COMPOSER_CAPABILITY = "context.composer"
CONTEXT_COMPOSER_PLUGIN_ID = "ai.branespace.fixture.context_composer"
CONTEXT_COMPOSER_PROVIDER_ID = "ai.branespace.fixture.context_composer.default"
SECOND_CONTEXT_COMPOSER_PLUGIN_ID = "ai.branespace.fixture.second_context_composer"
SECOND_CONTEXT_COMPOSER_PROVIDER_ID = "ai.branespace.fixture.second_context_composer.default"


class CapabilityBindingInspectionTests(unittest.TestCase):
    def test_missing_database_reports_unavailable_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_capability_bindings(
                home=app_home,
                requirements=(
                    CapabilityRoleBindingRequirement(
                        capability_name=CONTEXT_COMPOSER_CAPABILITY,
                        provider_id=CONTEXT_COMPOSER_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(Path(tmpdir) / "plugins",),
            )

            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(result.database_error, "Core storage unavailable")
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
            self.assertEqual(result.binding_count, 0)
            self.assertEqual(result.bindings, ())
            self.assertFalse(database_path(result.app_home).exists())

    def test_explicit_required_role_binding_returns_ready_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(
                plugin_source_root,
                CONTEXT_COMPOSER_PLUGIN_ID,
                CONTEXT_COMPOSER_PROVIDER_ID,
            )
            install_enable_activate_plugin(app_home, CONTEXT_COMPOSER_PLUGIN_ID, plugin_source_root)

            result = inspect_capability_bindings(
                home=app_home,
                requirements=(
                    CapabilityRoleBindingRequirement(
                        capability_name=CONTEXT_COMPOSER_CAPABILITY,
                        provider_id=CONTEXT_COMPOSER_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertTrue(result.binding_available)
        self.assertEqual(result.plan_state, "ready")
        self.assertEqual(result.reason, "all required capability roles are bound.")
        self.assertEqual(result.binding_count, 1)
        binding = result.bindings[0]
        self.assertEqual(binding.binding_state, "selected")
        self.assertEqual(binding.reason, "explicit provider matched capability.")
        self.assertEqual(binding.capability_name, CONTEXT_COMPOSER_CAPABILITY)
        self.assertTrue(binding.required)
        self.assertEqual(binding.requested_provider_id, CONTEXT_COMPOSER_PROVIDER_ID)
        self.assertEqual(binding.provider_count, 1)
        self.assertEqual(binding.provider_omitted_count, 0)
        self.assertEqual(binding.selected_provider_id, CONTEXT_COMPOSER_PROVIDER_ID)
        self.assertEqual(binding.selected_provider_plugin_id, CONTEXT_COMPOSER_PLUGIN_ID)
        self.assertEqual(binding.selected_capability_name, CONTEXT_COMPOSER_CAPABILITY)
        self.assertEqual(binding.selected_risk_class, "high")
        self.assertEqual(
            tuple(provider.provider_id for provider in binding.providers),
            (CONTEXT_COMPOSER_PROVIDER_ID,),
        )

    def test_single_available_required_role_without_explicit_binding_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(
                plugin_source_root,
                CONTEXT_COMPOSER_PLUGIN_ID,
                CONTEXT_COMPOSER_PROVIDER_ID,
            )
            install_enable_activate_plugin(app_home, CONTEXT_COMPOSER_PLUGIN_ID, plugin_source_root)

            result = inspect_capability_bindings(
                home=app_home,
                requirements=(
                    CapabilityRoleBindingRequirement(
                        capability_name=CONTEXT_COMPOSER_CAPABILITY,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertTrue(result.binding_available)
        self.assertEqual(result.plan_state, "blocked")
        self.assertEqual(result.reason, "one or more capability roles could not be bound.")
        binding = result.bindings[0]
        self.assertEqual(binding.binding_state, "unbound_required")
        self.assertEqual(
            binding.reason,
            "required capability role has available providers but no binding.",
        )
        self.assertEqual(binding.provider_count, 1)
        self.assertIsNone(binding.selected_provider_id)

    def test_multiple_available_required_role_providers_without_binding_are_ambiguous(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(
                plugin_source_root,
                CONTEXT_COMPOSER_PLUGIN_ID,
                CONTEXT_COMPOSER_PROVIDER_ID,
            )
            write_provider_fixture(
                plugin_source_root,
                SECOND_CONTEXT_COMPOSER_PLUGIN_ID,
                SECOND_CONTEXT_COMPOSER_PROVIDER_ID,
            )
            install_enable_activate_plugin(app_home, CONTEXT_COMPOSER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                SECOND_CONTEXT_COMPOSER_PLUGIN_ID,
                plugin_source_root,
            )

            result = inspect_capability_bindings(
                home=app_home,
                requirements=(
                    CapabilityRoleBindingRequirement(
                        capability_name=CONTEXT_COMPOSER_CAPABILITY,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertEqual(result.plan_state, "blocked")
        binding = result.bindings[0]
        self.assertEqual(binding.binding_state, "ambiguous")
        self.assertEqual(binding.reason, "required capability role has multiple providers.")
        self.assertEqual(binding.provider_count, 2)
        self.assertIsNone(binding.selected_provider_id)
        self.assertEqual(
            tuple(provider.provider_id for provider in binding.providers),
            (
                CONTEXT_COMPOSER_PROVIDER_ID,
                SECOND_CONTEXT_COMPOSER_PROVIDER_ID,
            ),
        )

    def test_optional_role_without_explicit_binding_is_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(
                plugin_source_root,
                CONTEXT_COMPOSER_PLUGIN_ID,
                CONTEXT_COMPOSER_PROVIDER_ID,
            )
            install_enable_activate_plugin(app_home, CONTEXT_COMPOSER_PLUGIN_ID, plugin_source_root)

            result = inspect_capability_bindings(
                home=app_home,
                requirements=(
                    CapabilityRoleBindingRequirement(
                        capability_name=CONTEXT_COMPOSER_CAPABILITY,
                        required=False,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertEqual(result.plan_state, "ready")
        binding = result.bindings[0]
        self.assertEqual(binding.binding_state, "omitted")
        self.assertEqual(binding.reason, "optional capability role was not explicitly bound.")
        self.assertEqual(binding.provider_count, 1)
        self.assertIsNone(binding.selected_provider_id)

    def test_binding_inspection_appends_no_events_and_changes_no_lifecycle_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(
                plugin_source_root,
                CONTEXT_COMPOSER_PLUGIN_ID,
                CONTEXT_COMPOSER_PROVIDER_ID,
            )
            install_enable_activate_plugin(app_home, CONTEXT_COMPOSER_PLUGIN_ID, plugin_source_root)
            before_events = event_types(app_home)
            before_lifecycle = lifecycle_states(app_home)

            inspect_capability_bindings(
                home=app_home,
                requirements=(
                    CapabilityRoleBindingRequirement(
                        capability_name=CONTEXT_COMPOSER_CAPABILITY,
                        provider_id=CONTEXT_COMPOSER_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(event_types(app_home), before_events)
            self.assertEqual(lifecycle_states(app_home), before_lifecycle)


class SelectedCapabilityBindingContract:
    def prepare_binding(self):
        self.source_root = self.root / "binding-plugins"
        write_provider_fixture(
            self.source_root, CONTEXT_COMPOSER_PLUGIN_ID, CONTEXT_COMPOSER_PROVIDER_ID
        )
        install_enable_activate_plugin(self.home, CONTEXT_COMPOSER_PLUGIN_ID, self.source_root)
        self.provider = self.enterContext(
            selection.select_core_storage(self.home)
        ).conversation_storage()

    def inspect_binding(self):
        return inspect_capability_bindings(
            home=self.home,
            plugin_source_roots=(self.source_root,),
            requirements=(
                CapabilityRoleBindingRequirement(
                    capability_name=CONTEXT_COMPOSER_CAPABILITY,
                    provider_id=CONTEXT_COMPOSER_PROVIDER_ID,
                ),
            ),
        )

    def event_head(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.head_sequence()

    def test_cli_binding_inspection_uses_initialized_selected_storage(self):
        self.prepare_binding()
        before = self.event_head()
        for _ in range(2):
            code, output, error = self.run_cli(
                [
                    "capability-bindings",
                    "inspect",
                    "--home",
                    str(self.home),
                    "--plugin-source-root",
                    str(self.source_root),
                    "--capability-name",
                    CONTEXT_COMPOSER_CAPABILITY,
                    "--provider-id",
                    CONTEXT_COMPOSER_PROVIDER_ID,
                ]
            )
            self.assertEqual((code, error), (0, ""), output + error)
            self.assertIn("Capability binding plan: ready", output)
            self.assertIn("selected_provider_id: " + CONTEXT_COMPOSER_PROVIDER_ID, output)
        self.assertEqual(self.event_head(), before)

    def test_disabled_provider_is_not_reported_as_a_bound_role(self):
        self.prepare_binding()
        self.assertEqual(self.inspect_binding().plan_state, "ready")
        disable_plugin(
            home=self.home,
            plugin_id=CONTEXT_COMPOSER_PLUGIN_ID,
            plugin_source_roots=(self.source_root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        before = self.event_head()
        result = self.inspect_binding()
        self.assertEqual(result.plan_state, "blocked")
        self.assertIsNone(result.bindings[0].selected_provider_id)
        self.assertEqual(self.event_head(), before)

    def test_binding_load_requires_the_captured_history(self):
        self.prepare_binding()
        before = self.event_head()
        original = binding_queries.load_plugin_runtime_providers
        observed = []

        def changed_history(**kwargs):
            history = kwargs["expected_history"]
            observed.append(history)
            kwargs["expected_history"] = replace(
                history, identity=replace(history.identity, store_id=str(uuid4()))
            )
            return original(**kwargs)

        with patch.object(binding_queries, "load_plugin_runtime_providers", changed_history):
            result = self.inspect_binding()
        self.assertEqual(len(observed), 1)
        self.assertFalse(result.binding_available)
        self.assertEqual(result.database_error, "Core storage unavailable")
        self.assertEqual(result.bindings, ())
        self.assertEqual(self.event_head(), before)

    def test_storage_failure_reports_no_connection_details(self):
        self.prepare_binding()
        before = self.event_head()
        with patch.object(
            selection,
            "select_core_storage",
            side_effect=CoreStorageUnavailable("private connection detail must not be presented"),
        ) as select:
            result = self.inspect_binding()
        select.assert_called_once_with(resolve_home(self.home))
        self.assertFalse(result.binding_available)
        self.assertEqual(result.database_error, "Core storage unavailable")
        self.assertNotIn("private connection detail", repr(result))
        self.assertEqual(self.event_head(), before)


class SQLiteSelectedCapabilityBindingTests(
    SelectedCapabilityBindingContract, SQLiteProvenanceFixture
):
    pass


class PostgreSQLSelectedCapabilityBindingTests(
    SelectedCapabilityBindingContract, PostgreSQLProvenanceFixture
):
    pass


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    selection.initialize_selected_core(app_home)
    return app_home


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


def write_provider_fixture(
    source_root: Path,
    plugin_id: str,
    provider_id: str,
) -> Path:
    module_name = plugin_id.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    plugin_dir.mkdir(parents=True)
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={provider_id!r},",
                f"        capability_name={CONTEXT_COMPOSER_CAPABILITY!r},",
                "        risk_class='high',",
                "    )",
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
) -> None:
    manifest = {
        "id": plugin_id,
        "name": plugin_id.rsplit(".", 1)[-1].replace("_", " ").title(),
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {"python": entrypoint},
        "capabilities": {
            "provides": [{"name": CONTEXT_COMPOSER_CAPABILITY, "risk_class": "high"}],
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
