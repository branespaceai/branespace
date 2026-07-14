from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.capability_invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
    LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
    inspect_capability_invocation_preflight,
    inspect_local_http_capability_invocation_preflight,
)
from branespace.app.services.permissions.commands import grant_permission
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.permissions import PermissionValidationError
from tests.test_capability_admission_inspection import (
    BROKEN_RUNTIME_PLUGIN_ID,
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_PROVIDER_PLUGIN_ID,
    HIGH_RISK_REASON,
    LOW_RISK_REASON,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    SECOND_HIGH_PROVIDER_ID,
    SECOND_HIGH_PROVIDER_PLUGIN_ID,
    event_types,
    grant_keys,
    initialized_home,
    install_enable_activate_plugin,
    lifecycle_states,
    write_broken_runtime_fixture,
    write_caller_fixture,
    write_manifest,
    write_provider_fixture,
)

LOW_HANDLERLESS_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.low_handlerless_provider"
LOW_HANDLERLESS_CALLER_PLUGIN_ID = "ai.branespace.fixture.low_handlerless_caller"
LOW_HANDLERLESS_CAPABILITY_NAME = "fixture.low.observe"
LOW_HANDLERLESS_PROVIDER_ID = "ai.branespace.fixture.low_handlerless_provider.default"
RAISING_HANDLER_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.raising_handler_provider"
RAISING_HANDLER_CALLER_PLUGIN_ID = "ai.branespace.fixture.raising_handler_caller"
RAISING_HANDLER_CAPABILITY_NAME = "fixture.raising.observe"
RAISING_HANDLER_PROVIDER_ID = "ai.branespace.fixture.raising_handler_provider.default"


class CapabilityInvocationPreflightTests(unittest.TestCase):
    def test_local_http_model_infer_is_denied_before_admission_or_home_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            with patch(
                "branespace.app.services.capability_invocation_preflights.queries."
                "inspect_capability_admission"
            ) as inspect_admission:
                result = inspect_local_http_capability_invocation_preflight(
                    home=app_home,
                    caller_plugin_id="fixture.model.caller",
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    provider_id="fixture.model.provider",
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertFalse(result.command_allowed)
            self.assertEqual(result.preflight_state, "command_denied")
            self.assertEqual(
                result.preflight_reason,
                LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
            )
            self.assertIsNone(result.admission_state)
            self.assertEqual(result.provider_count, 0)
            inspect_admission.assert_not_called()
            self.assertFalse(app_home.exists())

    def test_explicit_runtime_snapshot_bypasses_admission_runtime_loading(self) -> None:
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
                result = inspect_capability_invocation_preflight(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    runtime_loading_result=runtime_snapshot,
                )

        self.assertEqual(result.preflight_state, "ready")
        self.assertEqual(result.selected_provider_id, PROVIDER_ID)

    def test_invalid_caller_id_rejects_before_home_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                PermissionValidationError,
                "caller_plugin_id must not be empty or padded.",
            ):
                inspect_capability_invocation_preflight(
                    home=app_home,
                    caller_plugin_id=" padded ",
                    capability_name=CAPABILITY_NAME,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertFalse(app_home.exists())

    def test_disallowed_origin_is_command_denied_before_home_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin="remote.http",
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertIsNone(result.app_home)
            self.assertEqual(result.command_name, CAPABILITY_INVOCATION_COMMAND)
            self.assertEqual(result.command_origin, "remote.http")
            self.assertFalse(result.command_allowed)
            self.assertEqual(
                result.command_reason,
                "command kernel.capability_invocations.invoke is not allowed "
                "from origin remote.http.",
            )
            self.assertEqual(result.preflight_state, "command_denied")
            self.assertEqual(result.preflight_reason, result.command_reason)
            self.assertIsNone(result.admission_state)
            self.assertIsNone(result.admission_reason)
            self.assertIsNone(result.database_error)
            self.assertEqual(result.provider_count, 0)
            self.assertEqual(result.providers, ())
            self.assertIsNone(result.handler_ready)
            self.assertIsNone(result.selected_provider_handler_registered)
            self.assertEqual(result.provider_handler_count, 0)
            self.assertFalse(app_home.exists())

    def test_disallowed_origin_is_command_denied_before_selector_validation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=" padded.caller ",
                capability_name=" padded.capability ",
                command_origin="remote.http",
                provider_id=" padded.provider ",
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertIsNone(result.app_home)
            self.assertFalse(result.command_allowed)
            self.assertEqual(result.preflight_state, "command_denied")
            self.assertEqual(result.caller_plugin_id, " padded.caller ")
            self.assertEqual(result.capability_name, " padded.capability ")
            self.assertEqual(result.requested_provider_id, " padded.provider ")
            self.assertFalse(app_home.exists())

    def test_missing_database_is_unavailable_after_command_allow_without_creating_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(result.command_name, CAPABILITY_INVOCATION_COMMAND)
            self.assertEqual(result.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
            self.assertTrue(result.command_allowed)
            self.assertEqual(result.command_reason, "command origin allowed.")
            self.assertEqual(result.preflight_state, "unavailable")
            self.assertEqual(result.preflight_reason, "capability admission unavailable.")
            self.assertEqual(result.admission_state, "unavailable")
            self.assertIsNone(result.admission_reason)
            self.assertEqual(result.database_error, "database missing")
            self.assertIsNone(result.route_state)
            self.assertEqual(result.provider_count, 0)
            self.assertEqual(result.providers, ())
            self.assertIsNone(result.handler_ready)
            self.assertIsNone(result.selected_provider_handler_registered)
            self.assertEqual(result.provider_handler_count, 0)
            self.assertFalse(database_path(app_home).exists())

    def test_local_http_origin_is_admitted_without_creating_missing_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.command_allowed)
            self.assertEqual(result.command_origin, LOCAL_HTTP_COMMAND_ORIGIN)
            self.assertEqual(result.preflight_state, "unavailable")
            self.assertEqual(result.database_error, "database missing")
            self.assertFalse(database_path(app_home).exists())

    def test_repo_local_provider_and_caller_probe_are_ready(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.preflight_state, "ready")
            self.assertEqual(result.preflight_reason, LOW_RISK_REASON)
            self.assertEqual(result.admission_state, "admitted")
            self.assertEqual(result.admission_reason, LOW_RISK_REASON)
            self.assertEqual(result.route_state, "selected")
            self.assertEqual(result.selected_provider_id, PROVIDER_ID)
            self.assertEqual(result.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(result.selected_capability_name, CAPABILITY_NAME)
            self.assertEqual(result.selected_risk_class, "low")
            self.assertTrue(result.permission_allowed)
            self.assertTrue(result.caller_active)
            self.assertTrue(result.caller_declares_capability)
            self.assertEqual(
                tuple(provider.provider_id for provider in result.providers),
                (PROVIDER_ID,),
            )
            self.assertTrue(result.handler_ready)
            self.assertTrue(result.selected_provider_handler_registered)
            self.assertEqual(result.provider_handler_count, 1)
            self.assertEqual(
                [
                    (provider.provider_id, provider.handler_registered)
                    for provider in result.providers
                ],
                [(PROVIDER_ID, True)],
            )

    def test_handlerless_low_risk_selected_provider_is_handler_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_low_risk_handlerless_provider_fixture(plugin_source_root)
            write_low_risk_handlerless_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                LOW_HANDLERLESS_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=LOW_HANDLERLESS_CALLER_PLUGIN_ID,
                capability_name=LOW_HANDLERLESS_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.preflight_state, "handler_missing")
            self.assertEqual(
                result.preflight_reason,
                "selected provider has no registered handler.",
            )
            self.assertEqual(result.admission_state, "admitted")
            self.assertEqual(result.route_state, "selected")
            self.assertEqual(result.selected_provider_id, LOW_HANDLERLESS_PROVIDER_ID)
            self.assertTrue(result.permission_allowed)
            self.assertFalse(result.handler_ready)
            self.assertFalse(result.selected_provider_handler_registered)
            self.assertEqual(result.provider_handler_count, 0)
            self.assertEqual(
                [
                    (provider.provider_id, provider.handler_registered)
                    for provider in result.providers
                ],
                [(LOW_HANDLERLESS_PROVIDER_ID, False)],
            )

    def test_multiple_providers_without_explicit_provider_are_not_routed(self) -> None:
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

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.preflight_state, "not_routed")
            self.assertEqual(
                result.preflight_reason,
                "route ambiguous (capability has multiple active providers.)",
            )
            self.assertEqual(result.admission_state, "not_routed")
            self.assertEqual(result.route_state, "ambiguous")
            self.assertEqual(result.provider_count, 2)
            self.assertIsNone(result.selected_provider_id)
            self.assertIsNone(result.permission_allowed)

    def test_explicit_handlerless_provider_with_multiple_high_providers_is_handler_missing(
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
            grant_permission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id=SECOND_HIGH_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.preflight_state, "handler_missing")
            self.assertEqual(
                result.preflight_reason,
                "selected provider has no registered handler.",
            )
            self.assertEqual(result.admission_state, "admitted")
            self.assertEqual(result.route_state, "selected")
            self.assertEqual(result.route_reason, "explicit provider matched capability.")
            self.assertEqual(result.provider_count, 2)
            self.assertEqual(result.selected_provider_id, SECOND_HIGH_PROVIDER_ID)
            self.assertTrue(result.permission_allowed)
            self.assertFalse(result.handler_ready)
            self.assertFalse(result.selected_provider_handler_registered)
            self.assertEqual(result.provider_handler_count, 0)
            self.assertEqual(
                [
                    (provider.provider_id, provider.handler_registered)
                    for provider in result.providers
                ],
                [
                    (HIGH_PROVIDER_ID, False),
                    (SECOND_HIGH_PROVIDER_ID, False),
                ],
            )

    def test_unknown_explicit_provider_id_is_not_routed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id="ai.branespace.fixture.missing.default",
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.preflight_state, "not_routed")
            self.assertEqual(result.admission_state, "not_routed")
            self.assertEqual(result.route_state, "invalid_provider")
            self.assertEqual(result.route_reason, "requested provider is not active.")
            self.assertEqual(result.provider_count, 1)
            self.assertIsNone(result.selected_provider_id)
            self.assertIsNone(result.permission_allowed)

    def test_high_risk_selected_provider_denies_without_grant_then_ready_after_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            denied = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id=HIGH_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(denied.preflight_state, "admission_denied")
            self.assertEqual(denied.preflight_reason, HIGH_RISK_REASON)
            self.assertEqual(denied.admission_state, "denied")
            self.assertEqual(denied.route_state, "selected")
            self.assertEqual(denied.selected_provider_id, HIGH_PROVIDER_ID)
            self.assertFalse(denied.permission_allowed)
            self.assertEqual(denied.permission_reason, HIGH_RISK_REASON)
            self.assertFalse(denied.handler_ready)
            self.assertFalse(denied.selected_provider_handler_registered)
            self.assertEqual(denied.provider_handler_count, 0)

            grant_permission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            ready = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id=HIGH_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(ready.preflight_state, "handler_missing")
            self.assertEqual(
                ready.preflight_reason,
                "selected provider has no registered handler.",
            )
            self.assertEqual(ready.admission_state, "admitted")
            self.assertEqual(ready.selected_provider_id, HIGH_PROVIDER_ID)
            self.assertTrue(ready.permission_allowed)
            self.assertFalse(ready.handler_ready)
            self.assertFalse(ready.selected_provider_handler_registered)
            self.assertEqual(ready.provider_handler_count, 0)

    def test_handler_aware_preflight_does_not_invoke_registered_provider_handler(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_raising_handler_provider_fixture(plugin_source_root)
            write_raising_handler_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                RAISING_HANDLER_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                RAISING_HANDLER_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=RAISING_HANDLER_CALLER_PLUGIN_ID,
                capability_name=RAISING_HANDLER_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.preflight_state, "ready")
            self.assertTrue(result.handler_ready)
            self.assertTrue(result.selected_provider_handler_registered)
            self.assertEqual(result.provider_handler_count, 1)

    def test_source_discovery_error_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(root / "missing-plugins",),
            )

            self.assertEqual(result.preflight_state, "unavailable")
            self.assertEqual(result.admission_state, "unavailable")
            self.assertEqual(result.source_error_count, 1)
            self.assertEqual(result.source_conflict_count, 0)
            self.assertIsNone(result.route_state)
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

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.preflight_state, "unavailable")
            self.assertEqual(result.admission_state, "unavailable")
            self.assertEqual(result.runtime_failed_import_count, 1)
            self.assertEqual(result.runtime_failed_entrypoint_count, 0)
            self.assertEqual(result.runtime_failed_provider_validation_count, 0)
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.permission_allowed)

    def test_grant_read_failure_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute("DROP TABLE permission_grants")

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.preflight_state, "unavailable")
            self.assertEqual(result.admission_state, "unavailable")
            self.assertIsNotNone(result.grant_read_error)
            self.assertIn("permission_grants", result.grant_read_error or "")
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.permission_allowed)

    def test_preflight_appends_no_events_and_changes_no_lifecycle_or_grants(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            before_events = event_types(app_home)
            before_lifecycle = lifecycle_states(app_home)
            before_grants = grant_keys(app_home)

            inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(event_types(app_home), before_events)
            self.assertEqual(lifecycle_states(app_home), before_lifecycle)
            self.assertEqual(grant_keys(app_home), before_grants)

    def test_preflight_does_not_trigger_runtime_observations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)

            inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, event_types(app_home))


def write_low_risk_handlerless_provider_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "low_handlerless_provider"
    module_name = "low_handlerless_provider"
    write_manifest(
        plugin_dir,
        plugin_id=LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": LOW_HANDLERLESS_CAPABILITY_NAME, "risk_class": "low"}],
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
                f"        provider_id={LOW_HANDLERLESS_PROVIDER_ID!r},",
                f"        capability_name={LOW_HANDLERLESS_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_low_risk_handlerless_caller_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "low_handlerless_caller"
    module_name = "low_handlerless_caller"
    write_manifest(
        plugin_dir,
        plugin_id=LOW_HANDLERLESS_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[LOW_HANDLERLESS_CAPABILITY_NAME],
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


def write_raising_handler_provider_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "raising_handler_provider"
    module_name = "raising_handler_provider"
    write_manifest(
        plugin_dir,
        plugin_id=RAISING_HANDLER_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": RAISING_HANDLER_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def handle(*args, **kwargs):",
                "    raise AssertionError('provider handler must not be invoked')",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={RAISING_HANDLER_PROVIDER_ID!r},",
                f"        capability_name={RAISING_HANDLER_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_raising_handler_caller_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "raising_handler_caller"
    module_name = "raising_handler_caller"
    write_manifest(
        plugin_dir,
        plugin_id=RAISING_HANDLER_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[RAISING_HANDLER_CAPABILITY_NAME],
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


if __name__ == "__main__":
    unittest.main()
