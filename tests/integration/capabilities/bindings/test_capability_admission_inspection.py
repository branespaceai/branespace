from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.capabilities.admissions import inspect_capability_admission
from branespace.app.services.governance.capabilities.admissions.observations import (
    PermissionAdmissionObservation,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    revalidate_prepared_invocation,
)
from branespace.app.services.governance.permissions.commands import grant_permission
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.capabilities.capability_routing import (
    CapabilityRouteValidationError,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import PermissionValidationError
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError
from tests.support.capabilities.admission import (
    BROKEN_RUNTIME_PLUGIN_ID,
    BROWSER_CAPABILITY_NAME,
    BROWSER_PROVIDER_ID,
    BROWSER_PROVIDER_PLUGIN_ID,
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    EXPECTED_PROVIDER_DIAGNOSTIC_LIMIT,
    GRANT_MATCHED_REASON,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_PROVIDER_PLUGIN_ID,
    HIGH_RISK_REASON,
    LOW_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    SECOND_HIGH_PROVIDER_ID,
    SECOND_HIGH_PROVIDER_PLUGIN_ID,
    event_types,
    grant_and_revoke_permission_gate,
    grant_keys,
    lifecycle_states,
    many_provider_plugin_id,
    remove_canonical_grant_projection,
    write_broken_runtime_fixture,
    write_caller_fixture,
    write_many_provider_fixtures,
    write_provider_fixture,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.plugins.lifecycle import write_manifest as _write_manifest
from tests.support.substrate.home import initialized_home


class CapabilityAdmissionInspectionTests(unittest.TestCase):
    def test_unissued_supplied_facts_cannot_trigger_fallback_reads_or_runtime_loading(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / "not-created"
            request = CapabilityInvocationRequestEnvelope(
                invocation_id="invocation-1",
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=PROVIDER_ID,
                selected_provider_id=PROVIDER_ID,
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                payload={},
            )
            prepared = SimpleNamespace(
                preparation=SimpleNamespace(app_home=home),
                plugin_source_roots=(),
                runtime_loading_result=None,
                _storage_provider=None,
            )
            with (
                patch(
                    "branespace.app.services.governance.capabilities.admissions.queries."
                    "load_plugin_runtime_providers",
                    side_effect=AssertionError("Invalid supplied facts loaded a runtime"),
                ),
                patch(
                    "branespace.app.services.governance.permissions.storage.read_permission_grants",
                    side_effect=AssertionError("Invalid supplied facts opened storage"),
                ),
            ):
                result = revalidate_prepared_invocation(
                    prepared=prepared, request_envelope=request, _permission_observation=object()
                )
            self.assertEqual(result.preparation_state, "unavailable")
            self.assertEqual(result.preflight.admission_state, "unavailable")
            self.assertIsNone(result.request_envelope)
            self.assertFalse(home.exists())

    def test_permission_observation_requires_reader_issued_facts_and_actual_phase(self):
        with self.assertRaisesRegex(PermissionGrantReadError, "Current permission facts"):
            PermissionAdmissionObservation.from_current_facts(
                facts=SimpleNamespace(permissions=()),
                phase=object(),
                home=Path("/unused"),
                provider=object(),
                runtime=object(),
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
            )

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
            self.assertEqual(result.database_error, "Permission persistence is unavailable.")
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
                "branespace.app.services.governance.capabilities.admissions.queries."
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
            _write_manifest(
                plugin_source_root / "conflicted_one",
                plugin_id=plugin_id,
                entrypoint="conflicted_one:register",
                provides=[{"name": CAPABILITY_NAME, "risk_class": "low"}],
                requires=[],
            )
            _write_manifest(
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
            remove_canonical_grant_projection(
                app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                risk_class="low",
            )

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertFalse(result.admission_available)
            self.assertEqual(result.admission_state, "unavailable")
            self.assertIsNotNone(result.grant_read_error)
            self.assertEqual(
                result.grant_read_error,
                "Permission grants contradict canonical authority or are unavailable.",
            )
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


if __name__ == "__main__":
    unittest.main()
