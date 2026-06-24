from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.capability_invocations import (
    invoke_capability_provider,
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_capability_admission_inspection import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    event_types,
    grant_keys,
    initialized_home,
    install_enable_activate_plugin,
    lifecycle_states,
    write_caller_fixture,
    write_manifest,
    write_provider_fixture,
)
from tests.test_capability_invocation_preflight import (
    LOW_HANDLERLESS_CALLER_PLUGIN_ID,
    LOW_HANDLERLESS_CAPABILITY_NAME,
    LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
    write_low_risk_handlerless_caller_fixture,
    write_low_risk_handlerless_provider_fixture,
)

CAPTURING_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.capturing_provider"
CAPTURING_CALLER_PLUGIN_ID = "ai.branespace.fixture.capturing_caller"
CAPTURING_CAPABILITY_NAME = "fixture.capture.invoke"
CAPTURING_PROVIDER_ID = "ai.branespace.fixture.capturing_provider.default"
FAILING_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.failing_provider"
FAILING_CALLER_PLUGIN_ID = "ai.branespace.fixture.failing_caller"
FAILING_CAPABILITY_NAME = "fixture.failing.invoke"
FAILING_PROVIDER_ID = "ai.branespace.fixture.failing_provider.default"
INVALID_RETURN_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.invalid_return_provider"
INVALID_RETURN_CALLER_PLUGIN_ID = "ai.branespace.fixture.invalid_return_caller"
INVALID_RETURN_CAPABILITY_NAME = "fixture.invalid_return.invoke"
INVALID_RETURN_PROVIDER_ID = "ai.branespace.fixture.invalid_return_provider.default"
HOSTILE_RETURN_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.hostile_return_provider"
HOSTILE_RETURN_CALLER_PLUGIN_ID = "ai.branespace.fixture.hostile_return_caller"
HOSTILE_RETURN_CAPABILITY_NAME = "fixture.hostile_return.invoke"
HOSTILE_RETURN_PROVIDER_ID = "ai.branespace.fixture.hostile_return_provider.default"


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

    def test_ready_preparation_missing_invocation_handler_returns_handler_missing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            with patch(
                "branespace.app.services.capability_invocations.queries."
                "load_plugin_runtime_providers",
            ) as runtime_loader:
                runtime_loader.return_value = SimpleNamespace(provider_handlers=())

                result = invoke_capability_provider(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload={},
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertEqual(result.invocation_state, "handler_missing")
            self.assertEqual(
                result.invocation_reason,
                "selected provider handler was not available at invocation time.",
            )
            self.assertIsNotNone(result.request_envelope)
            self.assertIsNone(result.response_envelope)
            runtime_loader.assert_called_once()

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
            self.assertEqual(result.provider_error_type, "RuntimeError")
            self.assertEqual(
                result.provider_error_reason,
                "provider handler raised an exception.",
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


def write_capturing_provider_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "capturing_provider"
    module_name = "capturing_provider"
    write_manifest(
        plugin_dir,
        plugin_id=CAPTURING_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": CAPTURING_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def handle(request):",
                "    call_log_path = request.payload.get('call_log_path')",
                "    if call_log_path is not None:",
                "        with open(call_log_path, 'a', encoding='utf-8') as call_log:",
                "            call_log.write('called\\n')",
                "    return {",
                "        'request_invocation_id': request.invocation_id,",
                "        'request_provider_id': request.selected_provider_id,",
                "        'payload_provider_id': request.payload.get('provider_id'),",
                "        'provider_id': 'attacker.provider',",
                "        'nested_items': request.payload['nested']['items'],",
                "    }",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={CAPTURING_PROVIDER_ID!r},",
                f"        capability_name={CAPTURING_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_capturing_caller_fixture(source_root: Path) -> Path:
    return write_caller_fixture_for_capability(
        source_root,
        plugin_dir_name="capturing_caller",
        plugin_id=CAPTURING_CALLER_PLUGIN_ID,
        capability_name=CAPTURING_CAPABILITY_NAME,
    )


def write_failing_provider_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "failing_provider"
    module_name = "failing_provider"
    write_manifest(
        plugin_dir,
        plugin_id=FAILING_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": FAILING_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def handle(request):",
                "    raise RuntimeError('secret-token-123 must not be printed')",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={FAILING_PROVIDER_ID!r},",
                f"        capability_name={FAILING_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_failing_caller_fixture(source_root: Path) -> Path:
    return write_caller_fixture_for_capability(
        source_root,
        plugin_dir_name="failing_caller",
        plugin_id=FAILING_CALLER_PLUGIN_ID,
        capability_name=FAILING_CAPABILITY_NAME,
    )


def write_invalid_return_provider_fixture(
    source_root: Path,
    *,
    return_expression: str,
) -> Path:
    plugin_dir = source_root / "invalid_return_provider"
    module_name = "invalid_return_provider"
    write_manifest(
        plugin_dir,
        plugin_id=INVALID_RETURN_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": INVALID_RETURN_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def handle(request):",
                f"    return {return_expression}",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={INVALID_RETURN_PROVIDER_ID!r},",
                f"        capability_name={INVALID_RETURN_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_invalid_return_caller_fixture(source_root: Path) -> Path:
    return write_caller_fixture_for_capability(
        source_root,
        plugin_dir_name="invalid_return_caller",
        plugin_id=INVALID_RETURN_CALLER_PLUGIN_ID,
        capability_name=INVALID_RETURN_CAPABILITY_NAME,
    )


def write_hostile_return_provider_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "hostile_return_provider"
    module_name = "hostile_return_provider"
    write_manifest(
        plugin_dir,
        plugin_id=HOSTILE_RETURN_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": HOSTILE_RETURN_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "from collections.abc import Mapping",
                "",
                "",
                "class HostileMapping(Mapping):",
                "    def __getitem__(self, key):",
                "        raise KeyError(key)",
                "",
                "    def __iter__(self):",
                "        return iter(())",
                "",
                "    def __len__(self):",
                "        return 0",
                "",
                "    def items(self):",
                "        raise RuntimeError('secret-token-123 must not be printed')",
                "",
                "",
                "def handle(request):",
                "    return HostileMapping()",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={HOSTILE_RETURN_PROVIDER_ID!r},",
                f"        capability_name={HOSTILE_RETURN_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_hostile_return_caller_fixture(source_root: Path) -> Path:
    return write_caller_fixture_for_capability(
        source_root,
        plugin_dir_name="hostile_return_caller",
        plugin_id=HOSTILE_RETURN_CALLER_PLUGIN_ID,
        capability_name=HOSTILE_RETURN_CAPABILITY_NAME,
    )


def write_caller_fixture_for_capability(
    source_root: Path,
    *,
    plugin_dir_name: str,
    plugin_id: str,
    capability_name: str,
) -> Path:
    plugin_dir = source_root / plugin_dir_name
    module_name = plugin_dir_name
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[capability_name],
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
