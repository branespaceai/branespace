from __future__ import annotations

import io
import math
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.capabilities.invocations import (
    invoke_capability_provider,
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.capabilities.invocations import (
    queries as invocation_queries,
)
from branespace.app.services.governance.permissions.commands import (
    grant_permission,
    revoke_permission,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_PROVIDER_PLUGIN_ID,
    LOW_HANDLERLESS_CALLER_PLUGIN_ID,
    LOW_HANDLERLESS_CAPABILITY_NAME,
    LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    event_types,
    grant_keys,
    lifecycle_states,
    write_caller_fixture,
    write_low_risk_handlerless_caller_fixture,
    write_low_risk_handlerless_provider_fixture,
    write_provider_fixture,
)
from tests.support.capabilities.invocation import (
    CAPTURING_CALLER_PLUGIN_ID,
    CAPTURING_CAPABILITY_NAME,
    CAPTURING_PROVIDER_ID,
    CAPTURING_PROVIDER_PLUGIN_ID,
    CONTEXT_CALLER_PLUGIN_ID,
    CONTEXT_CAPABILITY_NAME,
    CONTEXT_PROVIDER_PLUGIN_ID,
    FAILING_CALLER_PLUGIN_ID,
    FAILING_CAPABILITY_NAME,
    FAILING_PROVIDER_PLUGIN_ID,
    HOSTILE_RETURN_CALLER_PLUGIN_ID,
    HOSTILE_RETURN_CAPABILITY_NAME,
    HOSTILE_RETURN_PROVIDER_PLUGIN_ID,
    INVALID_RETURN_CALLER_PLUGIN_ID,
    INVALID_RETURN_CAPABILITY_NAME,
    INVALID_RETURN_PROVIDER_PLUGIN_ID,
    OPENAI_CONNECTION_TYPE_ID,
    InvocationRecordingVault,
    create_context_default_connection,
    write_capturing_caller_fixture,
    write_capturing_provider_fixture,
    write_context_aware_caller_fixture,
    write_context_aware_provider_fixture,
    write_failing_caller_fixture,
    write_failing_provider_fixture,
    write_hostile_return_caller_fixture,
    write_hostile_return_provider_fixture,
    write_invalid_return_caller_fixture,
    write_invalid_return_provider_fixture,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home


class CapabilityProviderInvocationTests(unittest.TestCase):
    def test_ready_system_probe_invocation_returns_success_response_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(
                result.invocation_reason,
                "provider handler returned a JSON object.",
            )
            self.assertIsNotNone(result.request_envelope)
            self.assertIsNotNone(result.response_envelope)
            response = result.response_envelope
            self.assertEqual(response.provider_id, PROVIDER_ID)
            self.assertEqual(response.provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(response.capability_name, CAPABILITY_NAME)
            self.assertEqual(response.data["probe"], "system.provider_probe")

    def test_provider_receives_request_envelope_and_response_uses_host_metadata(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_capturing_provider_fixture(plugin_source_root)
            write_capturing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CAPTURING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CAPTURING_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            payload = {
                "provider_id": "attacker.provider",
                "nested": {"items": [1]},
            }

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=payload,
                plugin_source_roots=(plugin_source_root,),
            )

            payload["nested"]["items"].append(2)

            self.assertEqual(result.invocation_state, "succeeded")
            request = result.request_envelope
            self.assertIsInstance(request, CapabilityInvocationRequestEnvelope)
            self.assertEqual(request.selected_provider_id, CAPTURING_PROVIDER_ID)
            self.assertEqual(request.payload["nested"]["items"], [1])
            response = result.response_envelope
            self.assertEqual(response.invocation_id, request.invocation_id)
            self.assertEqual(response.provider_id, CAPTURING_PROVIDER_ID)
            self.assertEqual(response.provider_plugin_id, CAPTURING_PROVIDER_PLUGIN_ID)
            self.assertEqual(response.capability_name, CAPTURING_CAPABILITY_NAME)
            self.assertEqual(response.data["request_provider_id"], CAPTURING_PROVIDER_ID)
            self.assertEqual(response.data["payload_provider_id"], "attacker.provider")
            self.assertEqual(response.data["provider_id"], "attacker.provider")

    def test_context_aware_provider_receives_runtime_connection_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_context_aware_provider_fixture(plugin_source_root)
            write_context_aware_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CONTEXT_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CONTEXT_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            create_context_default_connection(app_home, plugin_source_root)
            vault = InvocationRecordingVault({"env:OPENAI_API_KEY": "runtime-secret"})

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
                capability_name=CONTEXT_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
                vault=vault,
            )

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(
            result.response_envelope.data["connection_type_id"],
            OPENAI_CONNECTION_TYPE_ID,
        )
        self.assertIs(result.response_envelope.data["secret_seen"], True)
        self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])

    def test_context_aware_provider_cannot_return_revealed_runtime_secret(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_context_aware_provider_fixture(
                plugin_source_root,
                returns_revealed_secret=True,
            )
            write_context_aware_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CONTEXT_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CONTEXT_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            create_context_default_connection(app_home, plugin_source_root)
            vault = InvocationRecordingVault({"env:OPENAI_API_KEY": "runtime-secret"})

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
                capability_name=CONTEXT_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
                vault=vault,
            )

        self.assertEqual(result.invocation_state, "response_invalid")
        self.assertEqual(result.invocation_reason, "provider response was not a valid JSON object.")
        self.assertEqual(result.response_error, "provider response was not a valid JSON object.")
        self.assertIsNone(result.response_envelope)
        self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
        self.assertNotIn("runtime-secret", result.invocation_reason)
        self.assertNotIn("runtime-secret", result.response_error or "")
        self.assertNotIn("runtime-secret", repr(result.response_envelope))

    def test_context_aware_provider_activity_rejects_exact_and_split_revealed_secret(
        self,
    ) -> None:
        canary = "runtime-secret-canary"
        cases = (
            (
                "safe",
                ("Safe upstream fragment. ", "Still safe."),
                "succeeded",
                [
                    ("output_text_delta", {"text": "Safe upstream fragment. "}),
                    ("output_text_delta", {"text": "Still safe."}),
                ],
            ),
            (
                "safe_prefix_flush",
                ("Safe runtime-secret-",),
                "succeeded",
                [
                    ("output_text_delta", {"text": "Safe "}),
                    ("output_text_delta", {"text": "runtime-secret-"}),
                ],
            ),
            ("exact", (canary,), "provider_failed", []),
            ("split", ("runtime-secret-", "canary"), "provider_failed", []),
        )
        for label, fragments, expected_state, expected_activity in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                app_home = initialized_home(root)
                plugin_source_root = root / "plugins"
                write_context_aware_provider_fixture(
                    plugin_source_root,
                    activity_text_fragments=fragments,
                )
                write_context_aware_caller_fixture(plugin_source_root)
                install_enable_activate_plugin(
                    app_home,
                    CONTEXT_PROVIDER_PLUGIN_ID,
                    plugin_source_root,
                )
                install_enable_activate_plugin(
                    app_home,
                    CONTEXT_CALLER_PLUGIN_ID,
                    plugin_source_root,
                )
                create_context_default_connection(app_home, plugin_source_root)
                vault = InvocationRecordingVault({"env:OPENAI_API_KEY": canary})
                emitted: list[tuple[str, dict[str, str]]] = []
                prepared = prepare_capability_provider_invocation(
                    home=app_home,
                    caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
                    capability_name=CONTEXT_CAPABILITY_NAME,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload={},
                    plugin_source_roots=(plugin_source_root,),
                    vault=vault,
                )
                stdout = io.StringIO()
                stderr = io.StringIO()

                with redirect_stdout(stdout), redirect_stderr(stderr):
                    result = invocation_queries._invoke_untyped_prepared_capability_provider(
                        prepared,
                        activity_sink=lambda kind, payload, emitted=emitted: emitted.append(
                            (kind, dict(payload))
                        ),
                    )

            self.assertEqual(result.invocation_state, expected_state)
            self.assertEqual(emitted, expected_activity)
            self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
            self.assertNotIn(canary, repr(result))
            self.assertNotIn(canary, repr(emitted))
            self.assertNotIn(canary, stdout.getvalue())
            self.assertNotIn(canary, stderr.getvalue())

    def test_context_aware_provider_hostile_secret_scan_failure_is_sanitized(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_context_aware_provider_fixture(
                plugin_source_root,
                returns_hostile_mapping_with_revealed_secret=True,
            )
            write_context_aware_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CONTEXT_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CONTEXT_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            create_context_default_connection(app_home, plugin_source_root)
            vault = InvocationRecordingVault({"env:OPENAI_API_KEY": "runtime-secret"})

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
                capability_name=CONTEXT_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
                vault=vault,
            )

        self.assertEqual(result.invocation_state, "response_invalid")
        self.assertEqual(result.invocation_reason, "provider response was not a valid JSON object.")
        self.assertEqual(result.response_error, "provider response was not a valid JSON object.")
        self.assertIsNone(result.response_envelope)
        self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
        self.assertNotIn("runtime-secret", result.invocation_reason)
        self.assertNotIn("runtime-secret", result.response_error or "")
        self.assertNotIn("runtime-secret", result.provider_error_reason or "")
        self.assertNotIn("runtime-secret", repr(result))

    def test_context_aware_provider_exception_type_name_cannot_leak_revealed_secret(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_context_aware_provider_fixture(
                plugin_source_root,
                raises_exception_type_named_revealed_secret=True,
            )
            write_context_aware_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CONTEXT_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CONTEXT_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            create_context_default_connection(app_home, plugin_source_root)
            vault = InvocationRecordingVault({"env:OPENAI_API_KEY": "runtime-secret"})

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
                capability_name=CONTEXT_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
                vault=vault,
            )

        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
        self.assertNotIn("runtime-secret", result.provider_error_type or "")
        self.assertEqual(result.provider_error_type, "ProviderError")
        self.assertEqual(
            result.provider_error_reason,
            "provider_failed",
        )
        self.assertEqual(
            result.invocation_reason,
            "provider handler raised an exception.",
        )
        self.assertNotIn("runtime-secret", result.provider_error_reason or "")
        self.assertNotIn("runtime-secret", result.invocation_reason)
        self.assertNotIn("runtime-secret", repr(result))

    def test_context_connection_failure_maps_to_provider_failed_without_secret_ref_leakage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_context_aware_provider_fixture(plugin_source_root)
            write_context_aware_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CONTEXT_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CONTEXT_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            create_context_default_connection(app_home, plugin_source_root)

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
                capability_name=CONTEXT_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
                vault=InvocationRecordingVault({}),
            )

        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(
            result.provider_error_reason,
            "provider_failed",
        )
        self.assertNotIn("OPENAI_API_KEY", result.invocation_reason)
        self.assertNotIn("OPENAI_API_KEY", result.provider_error_reason or "")

    def test_exact_provider_failure_value_survives_and_lookalikes_collapse(self) -> None:
        cases = (
            ("exact", "timeout"),
            ("subclass", "provider_failed"),
            ("malformed", "provider_failed"),
            ("exception_with_code", "provider_failed"),
        )
        for failure_outcome, expected_code in cases:
            with (
                self.subTest(failure_outcome=failure_outcome),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                root = Path(tmpdir)
                app_home = initialized_home(root)
                plugin_source_root = root / "plugins"
                write_failing_provider_fixture(
                    plugin_source_root,
                    failure_outcome=failure_outcome,
                )
                write_failing_caller_fixture(plugin_source_root)
                install_enable_activate_plugin(
                    app_home,
                    FAILING_PROVIDER_PLUGIN_ID,
                    plugin_source_root,
                )
                install_enable_activate_plugin(
                    app_home,
                    FAILING_CALLER_PLUGIN_ID,
                    plugin_source_root,
                )

                result = invoke_capability_provider(
                    home=app_home,
                    caller_plugin_id=FAILING_CALLER_PLUGIN_ID,
                    capability_name=FAILING_CAPABILITY_NAME,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload={},
                    plugin_source_roots=(plugin_source_root,),
                )

            self.assertEqual(result.invocation_state, "provider_failed")
            self.assertEqual(
                result.invocation_reason,
                "provider handler raised an exception.",
            )
            self.assertEqual(result.provider_error_type, "ProviderError")
            self.assertEqual(result.provider_error_reason, expected_code)
            self.assertNotIn("secret-token-123", repr(result))

    def test_provider_failure_class_spoof_is_an_ordinary_invalid_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_failing_provider_fixture(
                plugin_source_root,
                failure_outcome="class_spoof",
            )
            write_failing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                FAILING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                FAILING_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=FAILING_CALLER_PLUGIN_ID,
                capability_name=FAILING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertEqual(result.invocation_state, "response_invalid")
        self.assertIsNone(result.provider_error_type)
        self.assertIsNone(result.provider_error_reason)
        self.assertIsNone(result.response_envelope)

    def test_prepared_invocation_does_not_call_provider_until_invoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_capturing_provider_fixture(plugin_source_root)
            write_capturing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CAPTURING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CAPTURING_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            call_log_path = root / "provider-calls.log"

            prepared = prepare_capability_provider_invocation(
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={
                    "call_log_path": str(call_log_path),
                    "nested": {"items": [1]},
                },
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(prepared.preparation.preparation_state, "ready")
            self.assertIsNotNone(prepared.request_envelope)
            self.assertIsNone(prepared.response_envelope)
            self.assertFalse(call_log_path.exists())

            invoked = invoke_prepared_capability_provider(prepared)

            self.assertEqual(invoked.invocation_state, "succeeded")
            self.assertIsNotNone(invoked.response_envelope)
            self.assertEqual(invoked.response_envelope.data["nested_items"], [1])
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

    def test_prepared_invocation_uses_one_supplied_runtime_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_capturing_provider_fixture(plugin_source_root)
            write_capturing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CAPTURING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CAPTURING_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            runtime_generation = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )
            call_log_path = root / "provider-calls.log"
            prepared = prepare_capability_provider_invocation(
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={
                    "call_log_path": str(call_log_path),
                    "nested": {"items": [1]},
                },
                plugin_source_roots=(plugin_source_root,),
                runtime_loading_result=runtime_generation,
            )

            with patch(
                "branespace.app.services.governance.capabilities.invocations.queries."
                "load_plugin_runtime_providers",
                side_effect=AssertionError("prepared invocation reloaded the runtime"),
            ):
                invoked = invoke_prepared_capability_provider(prepared)

            self.assertIs(prepared.runtime_loading_result, runtime_generation)
            self.assertEqual(invoked.invocation_state, "succeeded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

    def test_prepared_invocation_revalidates_permission_before_provider_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_capturing_provider_fixture(plugin_source_root, risk_class="high")
            write_capturing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CAPTURING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CAPTURING_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            grant_permission(
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            call_log_path = root / "provider-calls.log"

            prepared = prepare_capability_provider_invocation(
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={
                    "call_log_path": str(call_log_path),
                    "nested": {"items": [1]},
                },
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(prepared.preparation.preparation_state, "ready")
            revoke_permission(
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            invoked = invoke_prepared_capability_provider(prepared)

            self.assertEqual(invoked.invocation_state, "admission_denied")
            self.assertIsNone(invoked.response_envelope)
            self.assertFalse(call_log_path.exists())

    def test_command_denied_short_circuits_before_payload_validation_and_home_resolution(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=" padded.caller ",
                capability_name=" padded.capability ",
                command_origin="remote.http",
                payload=object(),
                provider_id=" padded.provider ",
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertIsNone(result.app_home)
            self.assertEqual(result.invocation_state, "command_denied")
            self.assertIsNone(result.request_envelope)
            self.assertIsNone(result.response_envelope)
            self.assertFalse(app_home.exists())

    def test_payload_invalid_short_circuits_before_home_resolution_and_runtime_loading(
        self,
    ) -> None:
        invalid_payloads = (
            [],
            "text",
            1,
            True,
            None,
            {1: "non-string-key"},
            {"bad": math.nan},
            {"bad": object()},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=repr(payload)), tempfile.TemporaryDirectory() as tmpdir:
                app_home = Path(tmpdir) / ".branespace"

                result = invoke_capability_provider(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=payload,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

                self.assertEqual(result.invocation_state, "payload_invalid")
                self.assertIsNotNone(result.preparation)
                self.assertIsNone(result.request_envelope)
                self.assertIsNone(result.response_envelope)
                self.assertFalse(app_home.exists())

    def test_non_ready_preparation_states_do_not_invoke_handlers(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_db_home = ensure_home(Path(tmpdir) / "missing-db")
            unavailable = invoke_capability_provider(
                home=missing_db_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            self.assertEqual(unavailable.invocation_state, "unavailable")
            self.assertIsNone(unavailable.response_envelope)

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
            handler_missing = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=LOW_HANDLERLESS_CALLER_PLUGIN_ID,
                capability_name=LOW_HANDLERLESS_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )
            self.assertEqual(handler_missing.invocation_state, "handler_missing")
            self.assertIsNone(handler_missing.response_envelope)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            denied = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id=HIGH_PROVIDER_ID,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )
            self.assertEqual(denied.invocation_state, "admission_denied")
            self.assertIsNone(denied.response_envelope)

            not_routed = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id="ai.branespace.fixture.missing.default",
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )
            self.assertEqual(not_routed.invocation_state, "not_routed")
            self.assertIsNone(not_routed.response_envelope)

    def test_ready_preparation_with_missing_mounted_handler_revalidates_handler_missing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            prepared = prepare_capability_provider_invocation(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            self.assertEqual(prepared.preparation.preparation_state, "ready")
            runtime_generation = prepared.runtime_loading_result
            self.assertIsNotNone(runtime_generation)
            runtime_without_handlers = replace(runtime_generation, provider_handlers=())

            result = invoke_prepared_capability_provider(
                replace(
                    prepared,
                    runtime_loading_result=runtime_without_handlers,
                )
            )

            self.assertEqual(result.invocation_state, "handler_missing")
            self.assertEqual(
                result.invocation_reason,
                "selected provider has no registered handler.",
            )
            self.assertIsNone(result.request_envelope)
            self.assertIsNone(result.response_envelope)

    def test_provider_exception_maps_to_provider_failed_without_message_leakage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_failing_provider_fixture(plugin_source_root)
            write_failing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, FAILING_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, FAILING_CALLER_PLUGIN_ID, plugin_source_root)

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=FAILING_CALLER_PLUGIN_ID,
                capability_name=FAILING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.invocation_state, "provider_failed")
            self.assertEqual(result.provider_error_type, "ProviderError")
            self.assertEqual(
                result.provider_error_reason,
                "provider_failed",
            )
            self.assertNotIn("secret-token-123", result.invocation_reason)
            self.assertNotIn("secret-token-123", result.provider_error_reason or "")
            self.assertIsNone(result.response_envelope)

    def test_invalid_provider_return_maps_to_response_invalid(self) -> None:
        invalid_returns = (
            "['not-object']",
            "{'bad': object()}",
        )
        for return_expression in invalid_returns:
            with (
                self.subTest(return_expression=return_expression),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                root = Path(tmpdir)
                app_home = initialized_home(root)
                plugin_source_root = root / "plugins"
                write_invalid_return_provider_fixture(
                    plugin_source_root,
                    return_expression=return_expression,
                )
                write_invalid_return_caller_fixture(plugin_source_root)
                install_enable_activate_plugin(
                    app_home,
                    INVALID_RETURN_PROVIDER_PLUGIN_ID,
                    plugin_source_root,
                )
                install_enable_activate_plugin(
                    app_home,
                    INVALID_RETURN_CALLER_PLUGIN_ID,
                    plugin_source_root,
                )

                result = invoke_capability_provider(
                    home=app_home,
                    caller_plugin_id=INVALID_RETURN_CALLER_PLUGIN_ID,
                    capability_name=INVALID_RETURN_CAPABILITY_NAME,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload={},
                    plugin_source_roots=(plugin_source_root,),
                )

                self.assertEqual(result.invocation_state, "response_invalid")
                self.assertIsNotNone(result.response_error)
                self.assertIsNone(result.response_envelope)

    def test_hostile_provider_return_maps_to_response_invalid_without_message_leakage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_hostile_return_provider_fixture(plugin_source_root)
            write_hostile_return_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                HOSTILE_RETURN_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                HOSTILE_RETURN_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=HOSTILE_RETURN_CALLER_PLUGIN_ID,
                capability_name=HOSTILE_RETURN_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.invocation_state, "response_invalid")
            self.assertIsNotNone(result.response_error)
            self.assertNotIn("secret-token-123", result.invocation_reason)
            self.assertNotIn("secret-token-123", result.response_error or "")
            self.assertIsNone(result.response_envelope)

    def test_successful_invocation_has_no_durable_or_lifecycle_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            before_events = event_types(app_home)
            before_lifecycle = lifecycle_states(app_home)
            before_grants = grant_keys(app_home)

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(event_types(app_home), before_events)
            self.assertEqual(lifecycle_states(app_home), before_lifecycle)
            self.assertEqual(grant_keys(app_home), before_grants)

    def test_invocation_does_not_trigger_runtime_observations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)

            invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, event_types(app_home))


if __name__ == "__main__":
    unittest.main()
