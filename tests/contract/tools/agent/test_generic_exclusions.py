from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.governance.capabilities.invocation_envelopes import (
    prepare_capability_invocation_envelope,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
    inspect_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocation_traces import commands as traces
from branespace.app.services.governance.capabilities.invocations import (
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.governance.capabilities.invocations import queries as invocations
from branespace.app.services.governance.local_access.http_capability_invocations import (
    commands as http,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.extensions.plugins import PluginCapabilities
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

CAPABILITIES = (
    "agent.run.tool_use",
    "mcp.catalog.read",
    "mcp.tool.invoke",
    "connection.authorization.oauth.metadata.read",
    "connection.authorization.oauth.browser.launch",
    "connection.authorization.oauth.code.exchange",
    "connection.authorization.oauth.token.refresh",
    "connection.authorization.oauth.client.setup",
)
CALLER = "ai.branespace.fixture.caller"
PROVIDER = "ai.branespace.fixture.provider"


class AgentToolGenericExclusionTests(unittest.TestCase):
    def test_only_exact_names_are_reserved(self):
        for name in CAPABILITIES:
            self.assertIsNotNone(generic_capability_invocation_unsupported_reason(name))
            for neighbor in (name + ".custom", name + ".v1", name + "s"):
                self.assertIsNone(generic_capability_invocation_unsupported_reason(neighbor))
        for declaration in (
            {"requires": ["agent.run.tool_use"]},
            {"provides": [{"name": "agent.run.tool_use", "risk_class": "critical"}]},
        ):
            with self.assertRaises(ValueError):
                PluginCapabilities.from_value(declaration)
        with self.assertRaises(ValueError):
            ActivePluginDescriptor(CALLER, ("agent.run.tool_use",))
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor(PROVIDER),),
            providers=(),
        )
        with self.assertRaises(ValueError):
            registry.register_provider(
                ActiveCapabilityProviderDescriptor(
                    PROVIDER + ".gate",
                    PROVIDER,
                    "agent.run.tool_use",
                    "critical",
                )
            )
        self.assertEqual(registry.providers_for("agent.run.tool_use"), ())

    def test_preflight_envelope_direct_and_http_paths_deny_before_state_or_payload_access(self):
        for name in CAPABILITIES:
            kwargs = dict(
                home=Path("/must-not-be-used"),
                caller_plugin_id=CALLER,
                capability_name=name,
                command_origin="local.cli",
                provider_id=PROVIDER,
            )
            with (
                self.subTest(capability=name),
                patch(
                    "branespace.app.services.governance.capabilities.invocation_preflights.queries.inspect_capability_admission"
                ) as admission,
            ):
                result = inspect_capability_invocation_preflight(**kwargs)
                self.assertEqual(result.preflight_state, "command_denied")
                admission.assert_not_called()
            with patch.object(invocations, "prepare_capability_provider_invocation") as prepare:
                result = invocations.invoke_capability_provider(
                    storage_provider=object(), **kwargs, payload=object()
                )
                self.assertEqual(result.invocation_state, "command_denied")
                prepare.assert_not_called()
            with patch(
                "branespace.app.services.governance.capabilities.invocation_envelopes.queries.inspect_capability_invocation_preflight"
            ) as preflight:
                result = prepare_capability_invocation_envelope(**kwargs, payload=object())
                self.assertEqual(result.preparation_state, "command_denied")
                preflight.assert_not_called()
            with patch.object(http, "prepare_local_http_capability_provider_invocation") as prepare:
                result = http.invoke_capability_from_local_http(
                    home=kwargs["home"],
                    authority_scope="local-node:fixture",
                    idempotency_key="unused",
                    caller_plugin_id=CALLER,
                    capability_name=name,
                    payload=object(),
                    provider_id=PROVIDER,
                    storage_provider=None,
                )
                self.assertEqual(result.result_state, "command_denied")
                prepare.assert_not_called()

    def test_prepared_identity_mismatch_cannot_smuggle_a_reserved_capability(self):
        for name in CAPABILITIES:
            for position in range(3):
                identities = ["fixture.echo"] * 3
                identities[position] = name
                envelope = CapabilityInvocationRequestEnvelope(
                    invocation_id="fixture",
                    command_name="kernel.capability_invocations.invoke",
                    command_origin="local.cli",
                    caller_plugin_id=CALLER,
                    capability_name=identities[1],
                    requested_provider_id=PROVIDER,
                    selected_provider_id=PROVIDER,
                    selected_provider_plugin_id=PROVIDER,
                    selected_capability_name=identities[2],
                    selected_risk_class="critical",
                    payload={},
                )
                prepared = PreparedCapabilityProviderInvocation(
                    preparation=SimpleNamespace(
                        app_home=Path("/must-not-be-used"),
                        command_name="kernel.capability_invocations.invoke",
                        command_origin="local.cli",
                        command_allowed=True,
                        command_reason="fixture",
                        caller_plugin_id=CALLER,
                        capability_name=identities[0],
                        requested_provider_id=PROVIDER,
                        preparation_state="ready",
                        preparation_reason="fixture",
                        request_envelope=envelope,
                    ),
                    request_envelope=envelope,
                    response_envelope=None,
                    plugin_source_roots=(),
                )
                with (
                    self.subTest(capability=name, position=position),
                    patch.object(
                        invocations, "_invoke_untyped_prepared_capability_provider"
                    ) as dispatch,
                ):
                    result = invocations.invoke_prepared_capability_provider(prepared)
                    self.assertEqual(result.invocation_state, "command_denied")
                    dispatch.assert_not_called()

    def test_traced_calls_do_not_dispatch_or_persist_request_content(self):
        for name in CAPABILITIES:
            with (
                self.subTest(capability=name),
                patch.object(traces, "invoke_capability_provider") as invoke,
                patch.object(traces, "trace_capability_provider_invocation_result") as record,
            ):
                result = traces.invoke_capability_provider_with_trace(
                    storage_provider=object(),
                    home=Path("/must-not-be-used"),
                    caller_plugin_id=CALLER,
                    capability_name=name,
                    command_origin="local.cli",
                    payload=object(),
                    provider_id=PROVIDER,
                )
                self.assertEqual(result.trace_state, "skipped")
                self.assertEqual(result.invocation_result.invocation_state, "command_denied")
                invoke.assert_not_called()
                record.assert_not_called()
