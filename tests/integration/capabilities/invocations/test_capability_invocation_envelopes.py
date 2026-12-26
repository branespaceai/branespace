from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path
from types import MappingProxyType
from uuid import UUID

from branespace.app.services.governance.capabilities.invocation_envelopes import (
    prepare_capability_invocation_envelope,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
    CapabilityInvocationValidationError,
    freeze_invocation_json_object,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_RISK_REASON,
    LOW_HANDLERLESS_CALLER_PLUGIN_ID,
    LOW_HANDLERLESS_CAPABILITY_NAME,
    LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
    LOW_RISK_REASON,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    activate_probe,
    event_types,
    grant_keys,
    high_risk_inputs,
    lifecycle_states,
    write_low_risk_handlerless_caller_fixture,
    write_low_risk_handlerless_provider_fixture,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home


def _request(payload: object, *, requested_provider_id: str | None = None):
    return CapabilityInvocationRequestEnvelope(
        invocation_id="invocation-1",
        command_name="kernel.capability_invocations.invoke",
        command_origin="local.cli",
        caller_plugin_id="ai.branespace.fixture.caller",
        capability_name="fixture.observe",
        requested_provider_id=requested_provider_id,
        selected_provider_id="ai.branespace.fixture.provider.default",
        selected_provider_plugin_id="ai.branespace.fixture.provider",
        selected_capability_name="fixture.observe",
        selected_risk_class="low",
        payload=payload,
    )


def _invalid_object_payloads():
    return (
        {1: "non-string-key"},
        {"bad": math.nan},
        {"bad": math.inf},
        {"bad": b"bytes"},
        {"bad": {"set-value"}},
        {"bad": ("tuple",)},
        {"bad": object()},
        {"bad": lambda: None},
    )


class CapabilityInvocationEnvelopeDomainTests(unittest.TestCase):
    def test_request_envelope_freezes_payload_and_preserves_host_metadata(self) -> None:
        payload = {"prompt": "observe", "nested": {"items": [1, True, None]}}
        envelope = _request(payload)

        payload["prompt"] = "mutated"
        payload["nested"]["items"].append("mutated")

        self.assertIsInstance(envelope.payload, MappingProxyType)
        self.assertEqual(envelope.payload["prompt"], "observe")
        self.assertEqual(envelope.payload["nested"]["items"], [1, True, None])
        with self.assertRaises(TypeError):
            envelope.payload["prompt"] = "blocked"

    def test_request_payload_keys_do_not_override_host_metadata(self) -> None:
        envelope = _request(
            {
                "selected_provider_id": "attacker.override",
                "command_origin": "local.http",
            },
            requested_provider_id="ai.branespace.fixture.provider.default",
        )

        self.assertEqual(
            envelope.selected_provider_id,
            "ai.branespace.fixture.provider.default",
        )
        self.assertEqual(envelope.command_origin, "local.cli")
        self.assertEqual(envelope.payload["selected_provider_id"], "attacker.override")

    def test_request_payload_must_be_json_object(self) -> None:
        invalid_payloads = ([], "text", 1, True, None, *_invalid_object_payloads())

        for payload in invalid_payloads:
            with (
                self.subTest(payload=repr(payload)),
                self.assertRaises(CapabilityInvocationValidationError),
            ):
                _request(payload)

    def test_response_envelope_freezes_data_and_rejects_non_json_data(self) -> None:
        data = {"ok": True, "items": [{"value": 1}]}
        envelope = CapabilityInvocationResponseEnvelope(
            invocation_id="invocation-1",
            provider_id="ai.branespace.fixture.provider.default",
            provider_plugin_id="ai.branespace.fixture.provider",
            capability_name="fixture.observe",
            data=data,
        )
        data["items"][0]["value"] = 2

        self.assertEqual(envelope.data["items"][0]["value"], 1)
        self.assertIsInstance(envelope.data, MappingProxyType)

        with self.assertRaises(CapabilityInvocationValidationError):
            CapabilityInvocationResponseEnvelope(
                invocation_id="invocation-1",
                provider_id="ai.branespace.fixture.provider.default",
                provider_plugin_id="ai.branespace.fixture.provider",
                capability_name="fixture.observe",
                data=["not-object"],
            )

    def test_freeze_invocation_json_object_returns_immutable_copy(self) -> None:
        original = {"nested": {"items": [1, 2]}}
        frozen = freeze_invocation_json_object("payload", original)
        original["nested"]["items"].append(3)

        self.assertEqual(frozen["nested"]["items"], [1, 2])
        with self.assertRaises(TypeError):
            frozen["nested"] = {}


def _prepare(
    home: Path | None,
    payload: object,
    *,
    caller_plugin_id: str = CALLER_PLUGIN_ID,
    capability_name: str = CAPABILITY_NAME,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
    **options,
):
    result = prepare_capability_invocation_envelope(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        plugin_source_roots=plugin_source_roots,
        **options,
    )
    if result.preflight is not None:
        runtime = result.preflight.runtime_loading_result
        if runtime is not None and runtime is not options.get("runtime_loading_result"):
            runtime.close()
    return result


class CapabilityInvocationEnvelopePreparationTests(unittest.TestCase):
    def test_command_denied_short_circuits_before_payload_validation_and_home_resolution(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = _prepare(app_home, object(), command_origin="remote.http")

            self.assertIsNone(result.app_home)
            self.assertEqual(result.command_name, CAPABILITY_INVOCATION_COMMAND)
            self.assertEqual(result.command_origin, "remote.http")
            self.assertFalse(result.command_allowed)
            self.assertEqual(result.preparation_state, "command_denied")
            self.assertEqual(result.preparation_reason, result.command_reason)
            self.assertIsNone(result.payload_error)
            self.assertIsNone(result.preflight)
            self.assertIsNone(result.request_envelope)
            self.assertFalse(app_home.exists())

    def test_command_denied_short_circuits_before_selector_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = _prepare(
                app_home,
                object(),
                caller_plugin_id=" padded.caller ",
                capability_name=" padded.capability ",
                command_origin="remote.http",
                provider_id=" padded.provider ",
            )

            self.assertIsNone(result.app_home)
            self.assertFalse(result.command_allowed)
            self.assertEqual(result.preparation_state, "command_denied")
            self.assertEqual(result.caller_plugin_id, " padded.caller ")
            self.assertEqual(result.capability_name, " padded.capability ")
            self.assertEqual(result.requested_provider_id, " padded.provider ")
            self.assertIsNone(result.payload_error)
            self.assertIsNone(result.preflight)
            self.assertIsNone(result.request_envelope)
            self.assertFalse(app_home.exists())

    def test_local_http_origin_can_prepare_ready_request_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = activate_probe(initialized_home(Path(tmpdir)))
            result = _prepare(app_home, {}, command_origin=LOCAL_HTTP_COMMAND_ORIGIN)

            self.assertEqual(result.preparation_state, "ready")
            self.assertTrue(result.command_allowed)
            self.assertEqual(result.command_origin, LOCAL_HTTP_COMMAND_ORIGIN)
            self.assertIsNotNone(result.request_envelope)
            self.assertEqual(
                result.request_envelope.command_origin,
                LOCAL_HTTP_COMMAND_ORIGIN,
            )

    def test_payload_invalid_short_circuits_before_home_resolution_and_runtime_loading(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = _prepare(app_home, ["not-object"])

            self.assertIsNone(result.app_home)
            self.assertTrue(result.command_allowed)
            self.assertEqual(result.preparation_state, "payload_invalid")
            self.assertEqual(result.payload_error, "payload must be a JSON object.")
            self.assertEqual(result.preparation_reason, "payload must be a JSON object.")
            self.assertIsNone(result.preflight)
            self.assertIsNone(result.request_envelope)
            self.assertFalse(app_home.exists())

    def test_payload_invalid_rejects_non_json_object_content(self) -> None:
        for payload in _invalid_object_payloads():
            with self.subTest(payload=repr(payload)):
                result = _prepare(None, payload)

                self.assertEqual(result.preparation_state, "payload_invalid")
                self.assertIsNotNone(result.payload_error)
                self.assertIsNone(result.preflight)
                self.assertIsNone(result.request_envelope)

    def test_ready_preflight_produces_request_envelope_with_host_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = activate_probe(initialized_home(Path(tmpdir)))
            payload = {
                "selected_provider_id": "attacker.override",
                "nested": {"items": [1]},
            }

            result = _prepare(app_home, payload)

            self.assertEqual(result.preparation_state, "ready")
            self.assertEqual(result.preparation_reason, LOW_RISK_REASON)
            self.assertIsNotNone(result.preflight)
            self.assertIsNotNone(result.request_envelope)
            envelope = result.request_envelope
            self.assertIsNotNone(envelope)
            UUID(envelope.invocation_id)
            self.assertEqual(envelope.command_name, CAPABILITY_INVOCATION_COMMAND)
            self.assertEqual(envelope.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
            self.assertEqual(envelope.caller_plugin_id, CALLER_PLUGIN_ID)
            self.assertEqual(envelope.capability_name, CAPABILITY_NAME)
            self.assertIsNone(envelope.requested_provider_id)
            self.assertEqual(envelope.selected_provider_id, PROVIDER_ID)
            self.assertEqual(envelope.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(envelope.selected_capability_name, CAPABILITY_NAME)
            self.assertEqual(envelope.selected_risk_class, "low")
            self.assertEqual(
                envelope.payload["selected_provider_id"],
                "attacker.override",
            )

            payload["nested"]["items"].append(2)
            self.assertEqual(envelope.payload["nested"]["items"], [1])

    def test_non_ready_preflight_states_do_not_produce_request_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_low_risk_handlerless_provider_fixture(plugin_source_root)
            write_low_risk_handlerless_caller_fixture(plugin_source_root)
            for plugin_id in (LOW_HANDLERLESS_PROVIDER_PLUGIN_ID, LOW_HANDLERLESS_CALLER_PLUGIN_ID):
                install_enable_activate_plugin(app_home, plugin_id, plugin_source_root)

            result = _prepare(
                app_home,
                {},
                caller_plugin_id=LOW_HANDLERLESS_CALLER_PLUGIN_ID,
                capability_name=LOW_HANDLERLESS_CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.preparation_state, "handler_missing")
            self.assertIsNotNone(result.preflight)
            self.assertIsNone(result.request_envelope)

    def test_unavailable_not_routed_and_admission_denied_do_not_produce_envelopes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_db_home = ensure_home(Path(tmpdir) / "missing-db")
            unavailable = _prepare(missing_db_home, {})
            self.assertEqual(unavailable.preparation_state, "unavailable")
            self.assertIsNone(unavailable.request_envelope)

        with tempfile.TemporaryDirectory() as tmpdir:
            inputs = high_risk_inputs(initialized_home(Path(tmpdir)))
            denied = _prepare(**inputs, provider_id=HIGH_PROVIDER_ID, payload={})
            self.assertEqual(denied.preparation_state, "admission_denied")
            self.assertEqual(denied.preparation_reason, HIGH_RISK_REASON)
            self.assertIsNone(denied.request_envelope)

            not_routed = _prepare(
                **inputs, provider_id="ai.branespace.fixture.missing.default", payload={}
            )
            self.assertEqual(not_routed.preparation_state, "not_routed")
            self.assertIsNone(not_routed.request_envelope)

    def test_envelope_preparation_has_no_durable_or_lifecycle_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = activate_probe(initialized_home(Path(tmpdir)))
            before_events = event_types(app_home)
            before_lifecycle = lifecycle_states(app_home)
            before_grants = grant_keys(app_home)

            _prepare(app_home, {})

            self.assertEqual(event_types(app_home), before_events)
            self.assertEqual(lifecycle_states(app_home), before_lifecycle)
            self.assertEqual(grant_keys(app_home), before_grants)

    def test_envelope_preparation_does_not_trigger_runtime_observations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)

            _prepare(app_home, {})

            self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, event_types(app_home))
