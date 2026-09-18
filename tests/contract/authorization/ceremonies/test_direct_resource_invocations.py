import unittest

from branespace.kernel.domain.agent_tools.declarations.bindings import CONNECTION_COMMITMENT_FIELDS
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    capability_invocation_trace_payload,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.direct_invocations import (
    direct_resource_dispatch,
    direct_resource_trace,
    parse_direct_resource_trace,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.selections import (
    _TYPED_PARENT,
)
from tests.contract.tools.agent.test_binding_authority import DIGEST, typed_binding_payload


def records():
    binding = typed_binding_payload()
    parent = {key: binding.get(key, DIGEST) for key in _TYPED_PARENT}
    reservation = {
        "invocation_id": "11111111-1111-4111-8111-111111111111",
        "deadline_epoch_ms": 9999999999999,
        "consumer_binding": parent,
        "authority_scope": dict.fromkeys(CONNECTION_COMMITMENT_FIELDS, DIGEST),
        "request_digest": DIGEST,
        "oauth_fences": {
            "credential_revision": 1,
            "credential_use_fence_digest": DIGEST,
            "access_token_release_seal_digest": DIGEST,
        },
    }
    base = capability_invocation_trace_payload(
        invocation_id=reservation["invocation_id"],
        command_name="capabilities.invoke",
        command_origin="local.cli",
        caller_plugin_id="fixture.caller",
        capability_name=parent["capability_name"],
        requested_provider_id=parent["provider_id"],
        selected_provider_id=parent["provider_id"],
        selected_provider_plugin_id=parent["provider_plugin_id"],
        selected_capability_name=parent["capability_name"],
        selected_risk_class="low",
        invocation_state="unavailable",
        invocation_reason="Unavailable.",
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )
    marker = dict.fromkeys(
        (
            "target_digest",
            "request_commitment_digest",
            "approved_address_binding_digest",
            "compatibility_digest",
            "network_policy_digest",
            "bearer_response_guard_digest",
            "recipient_confidentiality_acceptance_digest",
        ),
        DIGEST,
    ) | {
        "schema_id": "connection.authorization.oauth.protected_resource_dispatch.v1",
        "schema_version": 1,
    }
    return base, reservation, direct_resource_dispatch(reservation, marker)


class DirectResourceTraceTests(unittest.TestCase):
    def test_stages_round_trip_without_request_or_response_payloads(self):
        base, reservation, dispatch = records()
        for marker, settlement in (
            (None, None),
            (dispatch, None),
            (
                dispatch,
                {
                    "state": "succeeded",
                    "diagnostic_code": None,
                    "response_admission_digest": DIGEST,
                },
            ),
            (
                dispatch,
                {
                    "state": "outcome_unknown",
                    "diagnostic_code": "credential_reflection_blocked",
                    "response_admission_digest": None,
                },
            ),
            (
                None,
                {
                    "state": "provider_failed",
                    "diagnostic_code": None,
                    "response_admission_digest": None,
                },
            ),
        ):
            trace = direct_resource_trace(
                base, reservation=reservation, dispatch=marker, settlement=settlement
            )
            self.assertEqual(parse_direct_resource_trace(trace), trace)
            self.assertFalse(trace["payload_persisted"])
            self.assertFalse(trace["response_data_persisted"])
            for patch in (
                {"schema_version": True},
                {"provider_error_reason": "private exception"},
                {"invocation_reason": "private response"},
                {"payload": "unexpected"},
            ):
                with self.assertRaises(ValueError):
                    parse_direct_resource_trace(dict(trace) | patch)

    def test_dispatch_cannot_be_relabelled_as_no_effect_and_success_requires_admission(self):
        base, reservation, dispatch = records()
        for state, admitted in (
            ("provider_failed", None),
            ("response_invalid", None),
            ("succeeded", None),
            ("outcome_unknown", DIGEST),
        ):
            with self.assertRaises(ValueError):
                direct_resource_trace(
                    base,
                    reservation=reservation,
                    dispatch=dispatch,
                    settlement={
                        "state": state,
                        "diagnostic_code": None,
                        "response_admission_digest": admitted,
                    },
                )
        with self.assertRaises(ValueError):
            direct_resource_trace(
                base,
                reservation=reservation,
                dispatch=dict(dispatch) | {"dispatch_fence_digest": "sha256:" + "f" * 64},
            )
