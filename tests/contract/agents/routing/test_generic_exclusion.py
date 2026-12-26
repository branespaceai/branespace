"""Routing input cannot enter generic invocation or generic payload tracing."""

import unittest
from unittest.mock import patch

from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    invoke_capability_provider_with_trace,
    trace_capability_provider_invocation_result,
)
from branespace.app.services.governance.capabilities.invocations import (
    invoke_prepared_capability_provider,
)
from tests.support.capabilities.generic_exclusions import GenericInvocationFixture

_INVOCATION = GenericInvocationFixture(
    invocation_id="forged-construction-transform-invocation",
    caller_plugin_id="ai.example.caller",
    provider_id="ai.example.construction_records.transform",
    provider_plugin_id="ai.example.construction_records",
)


class ProfileRoutingGenericExclusionTests(unittest.TestCase):
    def test_generic_entry_cannot_load_or_call_router(self):
        self.assertIsNotNone(generic_capability_invocation_unsupported_reason("profile.route"))
        with patch(
            "branespace.app.services.governance.capabilities.invocation_traces.commands."
            "invoke_capability_provider",
            side_effect=AssertionError("must not invoke"),
        ):
            result = invoke_capability_provider_with_trace(
                storage_provider=object(),
                home=None,
                caller_plugin_id="ai.branespace.core.conversations",
                capability_name="profile.route",
                command_origin="local.http",
                payload={},
            )
        self.assertEqual("skipped", result.trace_state)
        self.assertNotEqual("succeeded", result.invocation_result.invocation_state)

    def test_forged_preparation_cannot_enter_router(self):
        prepared = _INVOCATION.prepared(
            preparation_capability_name="profile.route",
            request_capability_name="profile.route",
            selected_capability_name="profile.route",
        )
        result = invoke_prepared_capability_provider(prepared)
        self.assertNotEqual("succeeded", result.invocation_state)

    def test_forged_generic_trace_cannot_record_routing_input(self):
        result = _INVOCATION.forged_result(
            result_capability_name="profile.route",
            preparation_capability_name="profile.route",
            request_capability_name="profile.route",
            selected_capability_name="profile.route",
        )
        self.assertEqual("skipped", trace_capability_provider_invocation_result(result).trace_state)
