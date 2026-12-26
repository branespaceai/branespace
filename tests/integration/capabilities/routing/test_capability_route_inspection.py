from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.capabilities.routes import inspect_capability_route
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.capabilities.capability_routing import (
    CapabilityRouteValidationError,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.capabilities.admission import (
    BROKEN_RUNTIME_PLUGIN_ID,
    BROWSER_CAPABILITY_NAME,
    BROWSER_PROVIDER_ID,
    BROWSER_PROVIDER_PLUGIN_ID,
    CAPABILITY_NAME,
    EXPECTED_PROVIDER_DIAGNOSTIC_LIMIT,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    SECOND_HIGH_PROVIDER_ID,
    SECOND_HIGH_PROVIDER_PLUGIN_ID,
    event_types,
    lifecycle_states,
    many_provider_plugin_id,
    write_broken_runtime_fixture,
    write_many_provider_fixtures,
    write_provider_fixture,
)
from tests.support.plugins.lifecycle import write_manifest
from tests.support.substrate.home import initialized_home


class CapabilityRouteInspectionTests(unittest.TestCase):
    def test_invalid_capability_name_rejects_before_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                CapabilityRouteValidationError,
                "capability_name must not be empty or padded.",
            ):
                inspect_capability_route(
                    home=app_home,
                    capability_name=" padded ",
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertFalse(app_home.exists())

    def test_invalid_provider_id_rejects_before_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                CapabilityRouteValidationError,
                "provider_id must not be empty or padded.",
            ):
                inspect_capability_route(
                    home=app_home,
                    capability_name=CAPABILITY_NAME,
                    provider_id=" padded ",
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertFalse(app_home.exists())

    def test_missing_database_reports_unavailable_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_capability_route(
                home=app_home,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(
                result.database_error, "Selected runtime storage facts are unavailable."
            )
            self.assertIsNone(result.runtime_lifecycle_error)
            self.assertIsNone(result.runtime_activation_error)
            self.assertEqual(result.runtime_failed_import_count, 0)
            self.assertEqual(result.runtime_failed_entrypoint_count, 0)
            self.assertEqual(result.runtime_failed_provider_validation_count, 0)
            self.assertEqual(result.source_error_count, 0)
            self.assertEqual(result.source_conflict_count, 0)
            self.assertEqual(result.capability_name, CAPABILITY_NAME)
            self.assertIsNone(result.requested_provider_id)
            self.assertFalse(result.route_available)
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.reason)
            self.assertEqual(result.provider_count, 0)
            self.assertIsNone(result.selected_provider_id)
            self.assertIsNone(result.selected_provider_plugin_id)
            self.assertIsNone(result.selected_capability_name)
            self.assertIsNone(result.selected_risk_class)
            self.assertEqual(result.providers, ())
            self.assertFalse(database_path(result.app_home).exists())

    def test_initialized_home_with_no_active_provider_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            result = inspect_capability_route(
                home=app_home,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.route_available)
            self.assertEqual(result.route_state, "none")
            self.assertEqual(result.reason, "capability has no active providers.")
            self.assertEqual(result.provider_count, 0)
            self.assertIsNone(result.selected_provider_id)
            self.assertEqual(result.providers, ())

    def test_provider_probe_active_returns_selected_route(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)

            result = inspect_capability_route(
                home=app_home,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.route_available)
            self.assertEqual(result.route_state, "selected")
            self.assertEqual(result.reason, "exactly one provider matched capability.")
            self.assertEqual(result.provider_count, 1)
            self.assertEqual(result.selected_provider_id, PROVIDER_ID)
            self.assertEqual(result.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(result.selected_capability_name, CAPABILITY_NAME)
            self.assertEqual(result.selected_risk_class, "low")
            self.assertEqual(
                tuple(provider.provider_id for provider in result.providers), (PROVIDER_ID,)
            )

    def test_two_distinct_providers_return_ambiguous_without_explicit_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_provider_fixture(
                plugin_source_root,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                SECOND_HIGH_PROVIDER_ID,
            )
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )

            result = inspect_capability_route(
                home=app_home,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(result.route_available)
            self.assertEqual(result.route_state, "ambiguous")
            self.assertEqual(result.provider_count, 2)
            self.assertIsNone(result.selected_provider_id)
            self.assertEqual(
                tuple(provider.provider_id for provider in result.providers),
                (HIGH_PROVIDER_ID, SECOND_HIGH_PROVIDER_ID),
            )

    def test_route_inspection_caps_provider_diagnostics_but_preserves_total_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            total_provider_count = EXPECTED_PROVIDER_DIAGNOSTIC_LIMIT + 5
            provider_ids = write_many_provider_fixtures(
                plugin_source_root,
                total_provider_count,
            )
            for index in range(total_provider_count):
                install_enable_activate_plugin(
                    app_home,
                    many_provider_plugin_id(index),
                    plugin_source_root,
                )

            result = inspect_capability_route(
                home=app_home,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(result.route_available)
            self.assertEqual(result.route_state, "ambiguous")
            self.assertEqual(result.provider_count, total_provider_count)
            self.assertEqual(len(result.providers), EXPECTED_PROVIDER_DIAGNOSTIC_LIMIT)
            self.assertEqual(result.provider_omitted_count, 5)
            self.assertEqual(
                tuple(provider.provider_id for provider in result.providers),
                tuple(sorted(provider_ids)[:EXPECTED_PROVIDER_DIAGNOSTIC_LIMIT]),
            )
            self.assertIsNone(result.selected_provider_id)

    def test_source_discovery_error_reports_unavailable_without_route_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_malformed_manifest(plugin_source_root / "broken" / "plugin.json")

            result = inspect_capability_route(
                home=app_home,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertFalse(result.route_available)
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.reason)
            self.assertEqual(result.source_error_count, 1)
            self.assertEqual(result.source_conflict_count, 0)
            self.assertEqual(result.provider_count, 0)
            self.assertEqual(result.provider_omitted_count, 0)
            self.assertEqual(result.providers, ())
            self.assertIsNone(result.selected_provider_id)

    def test_source_conflict_reports_unavailable_without_route_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            plugin_id = "ai.branespace.fixture.conflicted"
            write_manifest(
                plugin_source_root / "conflicted_one",
                plugin_id=plugin_id,
                entrypoint="conflicted_one:register",
                provides=[{"name": CAPABILITY_NAME, "risk_class": "low"}],
                requires=[],
            )
            write_manifest(
                plugin_source_root / "conflicted_two",
                plugin_id=plugin_id,
                entrypoint="conflicted_two:register",
                provides=[{"name": CAPABILITY_NAME, "risk_class": "low"}],
                requires=[],
            )

            result = inspect_capability_route(
                home=app_home,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertFalse(result.route_available)
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.reason)
            self.assertEqual(result.source_error_count, 0)
            self.assertEqual(result.source_conflict_count, 1)
            self.assertEqual(result.provider_count, 0)
            self.assertEqual(result.provider_omitted_count, 0)
            self.assertEqual(result.providers, ())
            self.assertIsNone(result.selected_provider_id)

    def test_explicit_provider_id_selects_matching_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_provider_fixture(
                plugin_source_root,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                SECOND_HIGH_PROVIDER_ID,
            )
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )

            result = inspect_capability_route(
                home=app_home,
                capability_name=HIGH_CAPABILITY_NAME,
                provider_id=SECOND_HIGH_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(result.route_available)
            self.assertEqual(result.route_state, "selected")
            self.assertEqual(result.reason, "explicit provider matched capability.")
            self.assertEqual(result.requested_provider_id, SECOND_HIGH_PROVIDER_ID)
            self.assertEqual(result.selected_provider_id, SECOND_HIGH_PROVIDER_ID)

    def test_unknown_explicit_provider_id_returns_invalid_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)

            result = inspect_capability_route(
                home=app_home,
                capability_name=HIGH_CAPABILITY_NAME,
                provider_id="ai.branespace.fixture.missing.default",
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(result.route_available)
            self.assertEqual(result.route_state, "invalid_provider")
            self.assertEqual(result.reason, "requested provider is not active.")
            self.assertEqual(result.provider_count, 1)
            self.assertIsNone(result.selected_provider_id)

    def test_provider_id_for_different_capability_returns_capability_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_provider_fixture(
                plugin_source_root,
                BROWSER_PROVIDER_PLUGIN_ID,
                BROWSER_PROVIDER_ID,
                capability_name=BROWSER_CAPABILITY_NAME,
            )
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, BROWSER_PROVIDER_PLUGIN_ID, plugin_source_root)

            result = inspect_capability_route(
                home=app_home,
                capability_name=HIGH_CAPABILITY_NAME,
                provider_id=BROWSER_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(result.route_available)
            self.assertEqual(result.route_state, "capability_mismatch")
            self.assertEqual(
                result.reason,
                "requested provider does not provide requested capability.",
            )
            self.assertEqual(result.provider_count, 1)
            self.assertIsNone(result.selected_provider_id)

    def test_runtime_import_failure_reports_unavailable_without_route_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_broken_runtime_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                BROKEN_RUNTIME_PLUGIN_ID,
                plugin_source_root,
            )

            result = inspect_capability_route(
                home=app_home,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertFalse(result.route_available)
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.reason)
            self.assertEqual(result.provider_count, 0)
            self.assertEqual(result.providers, ())
            self.assertIsNone(result.database_error)
            self.assertIsNone(result.runtime_lifecycle_error)
            self.assertIsNone(result.runtime_activation_error)
            self.assertEqual(result.runtime_failed_import_count, 1)
            self.assertEqual(result.runtime_failed_entrypoint_count, 0)
            self.assertEqual(result.runtime_failed_provider_validation_count, 0)

    def test_duplicate_provider_ids_make_route_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            duplicate_provider_id = "ai.branespace.fixture.duplicate_provider.default"
            write_provider_fixture(
                plugin_source_root,
                HIGH_PROVIDER_PLUGIN_ID,
                duplicate_provider_id,
            )
            write_provider_fixture(
                plugin_source_root,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                duplicate_provider_id,
            )
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )

            result = inspect_capability_route(
                home=app_home,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertFalse(result.route_available)
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.reason)
            self.assertEqual(result.runtime_failed_provider_validation_count, 2)
            self.assertEqual(result.provider_count, 0)
            self.assertEqual(result.providers, ())
            self.assertIsNone(result.selected_provider_id)

    def test_route_inspection_appends_no_events_and_changes_no_lifecycle_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            before_events = event_types(app_home)
            before_lifecycle = lifecycle_states(app_home)

            inspect_capability_route(
                home=app_home,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(event_types(app_home), before_events)
            self.assertEqual(lifecycle_states(app_home), before_lifecycle)

    def test_route_inspection_does_not_trigger_runtime_observations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)

            inspect_capability_route(
                home=app_home,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, event_types(app_home))


def install_enable_activate_plugin(
    app_home: Path,
    plugin_id: str,
    plugin_source_root: Path = PLUGIN_SOURCE_ROOT,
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


def write_malformed_manifest(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[]\n", encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
