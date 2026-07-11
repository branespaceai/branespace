from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.capability_admissions import inspect_capability_admission
from branespace.app.services.permissions.commands import grant_permission
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.app.services.plugins.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.capability_routing import CapabilityRouteValidationError
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.permissions import PermissionValidationError, RiskClass
from branespace.kernel.services.permissions.grants import PermissionGrantService

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"

PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
CALLER_PLUGIN_ID = "ai.branespace.system.caller_probe"
CAPABILITY_NAME = "system.provider_probe.observe"
PERMISSION_GATE_PROVIDER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe"
PERMISSION_GATE_PROVIDER_ID = "ai.branespace.system.permission_gate_probe.default"
PERMISSION_GATE_CALLER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe_caller"
PERMISSION_GATE_CAPABILITY_NAME = "system.permission_gate_probe.observe"

HIGH_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.high_provider"
HIGH_CALLER_PLUGIN_ID = "ai.branespace.fixture.high_caller"
SECOND_HIGH_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.second_high_provider"
BROWSER_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.browser_provider"
BROKEN_RUNTIME_PLUGIN_ID = "ai.branespace.fixture.broken_runtime"
HIGH_CAPABILITY_NAME = "fixture.high.observe"
BROWSER_CAPABILITY_NAME = "browser.navigate"
HIGH_PROVIDER_ID = "ai.branespace.fixture.high_provider.default"
SECOND_HIGH_PROVIDER_ID = "ai.branespace.fixture.second_high_provider.default"
BROWSER_PROVIDER_ID = "ai.branespace.fixture.browser_provider.default"
RUNTIME_PROBE_PLUGIN_ID = "ai.branespace.system.runtime_probe"
RUNTIME_OBSERVATION_EVENT_TYPE = "kernel.plugin.runtime.observation.recorded"
EXPECTED_PROVIDER_DIAGNOSTIC_LIMIT = 50

LOW_RISK_REASON = "declared low-risk capability allowed."
GRANT_MATCHED_REASON = "explicit grant matched."
HIGH_RISK_REASON = "risk class high requires an explicit grant."


class CapabilityAdmissionInspectionTests(unittest.TestCase):
    def test_invalid_caller_id_rejects_before_home_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                PermissionValidationError,
                "caller_plugin_id must not be empty or padded.",
            ):
                inspect_capability_admission(
                    home=app_home,
                    caller_plugin_id=" padded ",
                    capability_name=CAPABILITY_NAME,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertFalse(app_home.exists())

    def test_invalid_provider_id_rejects_before_home_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                CapabilityRouteValidationError,
                "provider_id must not be empty or padded.",
            ):
                inspect_capability_admission(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    provider_id=" padded ",
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertFalse(app_home.exists())

    def test_missing_database_unavailable_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(result.caller_plugin_id, CALLER_PLUGIN_ID)
            self.assertEqual(result.capability_name, CAPABILITY_NAME)
            self.assertIsNone(result.requested_provider_id)
            self.assertEqual(result.database_error, "database missing")
            self.assertIsNone(result.grant_read_error)
            self.assertFalse(result.admission_available)
            self.assertEqual(result.admission_state, "unavailable")
            self.assertIsNone(result.admission_reason)
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.route_reason)
            self.assertEqual(result.provider_count, 0)
            self.assertEqual(result.provider_omitted_count, 0)
            self.assertIsNone(result.selected_provider_id)
            self.assertIsNone(result.permission_allowed)
            self.assertIsNone(result.permission_reason)
            self.assertFalse(result.caller_active)
            self.assertFalse(result.caller_declares_capability)
            self.assertEqual(result.providers, ())
            self.assertFalse(database_path(result.app_home).exists())

    def test_repo_local_provider_and_caller_probe_admits_low_risk_capability(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.admission_available)
            self.assertEqual(result.admission_state, "admitted")
            self.assertEqual(result.admission_reason, LOW_RISK_REASON)
            self.assertEqual(result.route_state, "selected")
            self.assertEqual(result.route_reason, "exactly one provider matched capability.")
            self.assertEqual(result.provider_count, 1)
            self.assertEqual(result.provider_omitted_count, 0)
            self.assertEqual(result.selected_provider_id, PROVIDER_ID)
            self.assertEqual(result.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(result.selected_capability_name, CAPABILITY_NAME)
            self.assertEqual(result.selected_risk_class, "low")
            self.assertTrue(result.permission_allowed)
            self.assertEqual(result.permission_reason, LOW_RISK_REASON)
            self.assertTrue(result.caller_active)
            self.assertTrue(result.caller_declares_capability)
            self.assertEqual(
                tuple(provider.provider_id for provider in result.providers),
                (PROVIDER_ID,),
            )

    def test_explicit_runtime_snapshot_bypasses_runtime_loading(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            runtime_snapshot = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            with patch(
                "branespace.app.services.capability_admissions.queries."
                "load_plugin_runtime_providers",
                side_effect=AssertionError("runtime loader must not be called"),
            ):
                result = inspect_capability_admission(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    runtime_loading_result=runtime_snapshot,
                )

        self.assertEqual(result.admission_state, "admitted")
        self.assertEqual(result.selected_provider_id, PROVIDER_ID)

    def test_repo_local_permission_gate_probe_denies_before_grant_then_admits_after_cli_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)

            denied = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                provider_id=PERMISSION_GATE_PROVIDER_ID,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(denied.admission_available)
            self.assertEqual(denied.admission_state, "denied")
            self.assertEqual(denied.admission_reason, HIGH_RISK_REASON)
            self.assertEqual(denied.route_state, "selected")
            self.assertEqual(denied.route_reason, "explicit provider matched capability.")
            self.assertEqual(denied.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)
            self.assertEqual(
                denied.selected_provider_plugin_id,
                PERMISSION_GATE_PROVIDER_PLUGIN_ID,
            )
            self.assertEqual(denied.selected_capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(denied.selected_risk_class, "high")
            self.assertFalse(denied.permission_allowed)
            self.assertEqual(denied.permission_reason, HIGH_RISK_REASON)
            self.assertTrue(denied.caller_active)
            self.assertTrue(denied.caller_declares_capability)

            grant_permission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            admitted = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                provider_id=PERMISSION_GATE_PROVIDER_ID,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(admitted.admission_available)
            self.assertEqual(admitted.admission_state, "admitted")
            self.assertEqual(admitted.admission_reason, GRANT_MATCHED_REASON)
            self.assertEqual(admitted.route_state, "selected")
            self.assertEqual(admitted.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)
            self.assertEqual(
                admitted.selected_provider_plugin_id,
                PERMISSION_GATE_PROVIDER_PLUGIN_ID,
            )
            self.assertEqual(admitted.selected_capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(admitted.selected_risk_class, "high")
            self.assertTrue(admitted.permission_allowed)
            self.assertEqual(admitted.permission_reason, GRANT_MATCHED_REASON)

    def test_repo_local_permission_gate_probe_denies_after_revoked_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            grant_and_revoke_permission_gate(app_home)

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                provider_id=PERMISSION_GATE_PROVIDER_ID,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.admission_available)
            self.assertEqual(result.admission_state, "denied")
            self.assertEqual(result.admission_reason, HIGH_RISK_REASON)
            self.assertEqual(result.route_state, "selected")
            self.assertEqual(result.route_reason, "explicit provider matched capability.")
            self.assertEqual(result.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)
            self.assertEqual(
                result.selected_provider_plugin_id,
                PERMISSION_GATE_PROVIDER_PLUGIN_ID,
            )
            self.assertEqual(result.selected_capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(result.selected_risk_class, "high")
            self.assertFalse(result.permission_allowed)
            self.assertEqual(result.permission_reason, HIGH_RISK_REASON)
            self.assertTrue(result.caller_active)
            self.assertTrue(result.caller_declares_capability)

    def test_multiple_providers_without_explicit_provider_are_not_routed_ambiguous(self) -> None:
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
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(result.admission_available)
            self.assertEqual(result.admission_state, "not_routed")
            self.assertEqual(
                result.admission_reason,
                "route ambiguous (capability has multiple active providers.)",
            )
            self.assertEqual(result.route_state, "ambiguous")
            self.assertEqual(result.route_reason, "capability has multiple active providers.")
            self.assertEqual(result.provider_count, 2)
            self.assertIsNone(result.selected_provider_id)
            self.assertIsNone(result.permission_allowed)
            self.assertIsNone(result.permission_reason)
            self.assertTrue(result.caller_active)
            self.assertTrue(result.caller_declares_capability)
            self.assertEqual(
                tuple(provider.provider_id for provider in result.providers),
                (HIGH_PROVIDER_ID, SECOND_HIGH_PROVIDER_ID),
            )

    def test_explicit_high_risk_provider_denies_without_grant_then_admits_after_cli_grant(
        self,
    ) -> None:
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
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            denied = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                provider_id=SECOND_HIGH_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(denied.admission_available)
            self.assertEqual(denied.admission_state, "denied")
            self.assertEqual(denied.admission_reason, HIGH_RISK_REASON)
            self.assertEqual(denied.route_state, "selected")
            self.assertEqual(denied.route_reason, "explicit provider matched capability.")
            self.assertEqual(denied.selected_provider_id, SECOND_HIGH_PROVIDER_ID)
            self.assertEqual(
                denied.selected_provider_plugin_id,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
            )
            self.assertEqual(denied.selected_risk_class, "high")
            self.assertFalse(denied.permission_allowed)
            self.assertEqual(denied.permission_reason, HIGH_RISK_REASON)

            grant_permission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            admitted = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                provider_id=SECOND_HIGH_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(admitted.admission_available)
            self.assertEqual(admitted.admission_state, "admitted")
            self.assertEqual(admitted.admission_reason, GRANT_MATCHED_REASON)
            self.assertTrue(admitted.permission_allowed)
            self.assertEqual(admitted.permission_reason, GRANT_MATCHED_REASON)
            self.assertEqual(admitted.selected_provider_id, SECOND_HIGH_PROVIDER_ID)

    def test_unknown_provider_id_is_not_routed_invalid_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                provider_id="ai.branespace.fixture.missing.default",
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(result.admission_available)
            self.assertEqual(result.admission_state, "not_routed")
            self.assertEqual(result.route_state, "invalid_provider")
            self.assertEqual(result.route_reason, "requested provider is not active.")
            self.assertEqual(
                result.admission_reason,
                "route invalid_provider (requested provider is not active.)",
            )
            self.assertEqual(result.provider_count, 1)
            self.assertIsNone(result.selected_provider_id)
            self.assertIsNone(result.permission_allowed)

    def test_provider_capability_mismatch_is_not_routed(self) -> None:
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
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, BROWSER_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                provider_id=BROWSER_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(result.admission_available)
            self.assertEqual(result.admission_state, "not_routed")
            self.assertEqual(result.route_state, "capability_mismatch")
            self.assertEqual(
                result.route_reason,
                "requested provider does not provide requested capability.",
            )
            self.assertEqual(
                result.admission_reason,
                "route capability_mismatch "
                "(requested provider does not provide requested capability.)",
            )
            self.assertEqual(result.provider_count, 1)
            self.assertIsNone(result.selected_provider_id)
            self.assertIsNone(result.permission_allowed)

    def test_source_discovery_error_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            missing_source_root = root / "missing-plugins"

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(missing_source_root,),
            )

            self.assertFalse(result.admission_available)
            self.assertEqual(result.admission_state, "unavailable")
            self.assertIsNone(result.admission_reason)
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.route_reason)
            self.assertEqual(result.source_error_count, 1)
            self.assertEqual(result.source_conflict_count, 0)
            self.assertEqual(result.provider_count, 0)
            self.assertEqual(result.providers, ())
            self.assertIsNone(result.permission_allowed)

    def test_source_conflict_is_unavailable(self) -> None:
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

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertFalse(result.admission_available)
            self.assertEqual(result.admission_state, "unavailable")
            self.assertIsNone(result.admission_reason)
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.route_reason)
            self.assertEqual(result.source_error_count, 0)
            self.assertEqual(result.source_conflict_count, 1)
            self.assertEqual(result.provider_count, 0)
            self.assertEqual(result.providers, ())

    def test_runtime_import_failure_for_requested_capability_is_unavailable(self) -> None:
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

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertFalse(result.admission_available)
            self.assertEqual(result.admission_state, "unavailable")
            self.assertIsNone(result.admission_reason)
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.route_reason)
            self.assertIsNone(result.permission_allowed)
            self.assertEqual(result.runtime_failed_import_count, 1)
            self.assertEqual(result.runtime_failed_entrypoint_count, 0)
            self.assertEqual(result.runtime_failed_provider_validation_count, 0)

    def test_grant_read_failure_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute("DROP TABLE permission_grants")

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertFalse(result.admission_available)
            self.assertEqual(result.admission_state, "unavailable")
            self.assertIsNotNone(result.grant_read_error)
            self.assertIn("permission_grants", result.grant_read_error or "")
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.route_reason)
            self.assertIsNone(result.permission_allowed)

    def test_provider_diagnostics_cap_at_50_with_omitted_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            total_provider_count = EXPECTED_PROVIDER_DIAGNOSTIC_LIMIT + 5
            provider_ids = write_many_provider_fixtures(
                plugin_source_root,
                total_provider_count,
            )
            write_caller_fixture(plugin_source_root)
            for index in range(total_provider_count):
                install_enable_activate_plugin(
                    app_home,
                    many_provider_plugin_id(index),
                    plugin_source_root,
                )
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(result.admission_available)
            self.assertEqual(result.admission_state, "not_routed")
            self.assertEqual(result.route_state, "ambiguous")
            self.assertEqual(result.provider_count, total_provider_count)
            self.assertEqual(len(result.providers), EXPECTED_PROVIDER_DIAGNOSTIC_LIMIT)
            self.assertEqual(result.provider_omitted_count, 5)
            self.assertEqual(
                tuple(provider.provider_id for provider in result.providers),
                tuple(sorted(provider_ids)[:EXPECTED_PROVIDER_DIAGNOSTIC_LIMIT]),
            )

    def test_admission_inspection_appends_no_events_and_changes_no_lifecycle_or_grants(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            before_events = event_types(app_home)
            before_lifecycle = lifecycle_states(app_home)
            before_grants = grant_keys(app_home)

            inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(event_types(app_home), before_events)
            self.assertEqual(lifecycle_states(app_home), before_lifecycle)
            self.assertEqual(grant_keys(app_home), before_grants)

    def test_admission_inspection_does_not_trigger_runtime_observations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)

            inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, event_types(app_home))


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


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


def grant_and_revoke_permission_gate(app_home: Path) -> None:
    grant_permission(
        home=app_home,
        caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
        capability_name=PERMISSION_GATE_CAPABILITY_NAME,
        risk_class="high",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    with closing(connect_database(database_path(app_home))) as connection:
        service = PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        service.revoke(
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            actor_id="revoke-user",
        )


def write_many_provider_fixtures(source_root: Path, total_provider_count: int) -> tuple[str, ...]:
    provider_ids = tuple(many_provider_id(index) for index in range(total_provider_count))
    for index, provider_id in enumerate(provider_ids):
        write_provider_fixture(
            source_root,
            many_provider_plugin_id(index),
            provider_id,
        )
    return provider_ids


def many_provider_plugin_id(index: int) -> str:
    return f"ai.branespace.fixture.many_provider_{index:03d}"


def many_provider_id(index: int) -> str:
    return f"ai.branespace.fixture.many_provider_{index:03d}.default"


def write_provider_fixture(
    source_root: Path,
    plugin_id: str,
    provider_id: str,
    *,
    capability_name: str = HIGH_CAPABILITY_NAME,
) -> Path:
    module_name = plugin_id.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    plugin_dir.mkdir(parents=True)
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        provides=[{"name": capability_name, "risk_class": "high"}],
        requires=[],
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
                f"        capability_name={capability_name!r},",
                "        risk_class='high',",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_caller_fixture(source_root: Path) -> Path:
    module_name = HIGH_CALLER_PLUGIN_ID.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    plugin_dir.mkdir(parents=True)
    write_manifest(
        plugin_dir,
        plugin_id=HIGH_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[HIGH_CAPABILITY_NAME],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    return None",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_broken_runtime_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "broken_runtime"
    plugin_dir.mkdir(parents=True)
    write_manifest(
        plugin_dir,
        plugin_id=BROKEN_RUNTIME_PLUGIN_ID,
        entrypoint="missing_runtime:register",
        provides=[{"name": CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    return plugin_dir / "plugin.json"


def write_manifest(
    plugin_dir: Path,
    *,
    plugin_id: str,
    entrypoint: str,
    provides: list[dict[str, str]],
    requires: list[str],
) -> None:
    manifest = {
        "id": plugin_id,
        "name": plugin_id.rsplit(".", 1)[-1].replace("_", " ").title(),
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {"python": entrypoint},
        "capabilities": {
            "provides": provides,
            "requires": requires,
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


def grant_keys(app_home: Path) -> tuple[tuple[str, str, str], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            (
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
            )
            for grant in SQLitePermissionGrantStore(connection).list_grants()
        )


if __name__ == "__main__":
    unittest.main()
