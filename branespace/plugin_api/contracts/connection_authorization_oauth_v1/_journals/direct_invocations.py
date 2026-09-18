"""Closed direct OAuth stages in the existing capability invocation trace family."""

from branespace.kernel.domain.agent_tools.declarations.bindings import CONNECTION_COMMITMENT_FIELDS
from branespace.kernel.domain.agent_tools.execution.operations import _protected_resource_dispatch
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_PAYLOAD_FIELDS,
    parse_capability_invocation_trace_payload,
)

from .._protocol.registration import _identifier
from .._protocol.selections import _TYPED_PARENT
from .._protocol.values import bounded_value, digest, identity, record, value_digest

DIRECT_TRACE_VERSION = 3
DIRECT_TRACE_FIELD = "protected_resource_invocation"
DISPATCH_PROTOCOL = "connection.authorization.oauth.direct_dispatch_fence.v1"
RESERVATION_FIELDS = frozenset(
    (
        "invocation_id",
        "deadline_epoch_ms",
        "consumer_binding",
        "authority_scope",
        "request_digest",
        "oauth_fences",
    )
)
_REASONS = {
    "reserved": "Protected-resource invocation reserved.",
    "dispatch_started": "Protected-resource dispatch acknowledged.",
    "succeeded": "Protected-resource response admitted.",
    "provider_failed": "Protected-resource invocation failed before dispatch.",
    "response_invalid": "Protected-resource request or response was invalid.",
    "outcome_unknown": "Protected-resource outcome could not be proven.",
}


def direct_resource_reservation(value):
    value = record(value, RESERVATION_FIELDS)
    identity(value["invocation_id"])
    deadline = value["deadline_epoch_ms"]
    if type(deadline) is not int or not 0 < deadline < 2**63:
        raise ValueError("oauth_direct_reservation_invalid")
    digest(value["request_digest"])
    parent = record(value["consumer_binding"], _TYPED_PARENT)
    for key, item in parent.items():
        (digest if key.endswith("digest") or key == "runtime_artifact_revision" else _identifier)(
            item
        )
    for item in record(value["authority_scope"], CONNECTION_COMMITMENT_FIELDS).values():
        digest(item)
    if (
        parent["protected_resource_compatibility_facet_digest"]
        != value["authority_scope"]["oauth_protected_resource_compatibility_digest"]
    ):
        raise ValueError("oauth_direct_reservation_invalid")
    fences = record(
        value["oauth_fences"],
        (
            "credential_revision",
            "credential_use_fence_digest",
            "access_token_release_seal_digest",
        ),
    )
    if (
        type(fences["credential_revision"]) is not int
        or not 0 < fences["credential_revision"] < 2**63
    ):
        raise ValueError("oauth_direct_reservation_invalid")
    digest(fences["credential_use_fence_digest"])
    digest(fences["access_token_release_seal_digest"])
    return bounded_value(value, maximum_bytes=16384)


def direct_resource_dispatch(reservation, protected_resource_dispatch):
    reservation = direct_resource_reservation(reservation)
    dispatch = _protected_resource_dispatch(
        protected_resource_dispatch, reservation["authority_scope"]
    )
    return bounded_value(
        {
            "protected_resource_dispatch": dispatch,
            "dispatch_fence_digest": value_digest(
                DISPATCH_PROTOCOL,
                {
                    "reservation": reservation,
                    "protected_resource_dispatch": dispatch,
                },
            ),
        }
    )


def direct_resource_trace(base, *, reservation, dispatch=None, settlement=None):
    reservation = direct_resource_reservation(reservation)
    base = parse_capability_invocation_trace_payload(base)
    if dispatch is not None:
        supplied = record(dispatch, ("protected_resource_dispatch", "dispatch_fence_digest"))
        dispatch = direct_resource_dispatch(reservation, supplied["protected_resource_dispatch"])
        if supplied != dispatch:
            raise ValueError("oauth_direct_dispatch_invalid")
    state = "reserved" if dispatch is None else "dispatch_started"
    if settlement is not None:
        settlement = record(settlement, ("state", "diagnostic_code", "response_admission_digest"))
        state = settlement["state"]
        if state not in {"succeeded", "provider_failed", "response_invalid", "outcome_unknown"}:
            raise ValueError("oauth_direct_settlement_invalid")
        admitted = settlement["response_admission_digest"]
        diagnostic = settlement["diagnostic_code"]
        if diagnostic not in (None, "credential_reflection_blocked"):
            raise ValueError("oauth_direct_settlement_invalid")
        if admitted is not None:
            digest(admitted)
        if (
            (state == "succeeded") != (admitted is not None)
            or state == "succeeded"
            and dispatch is None
            or dispatch is not None
            and state not in ("succeeded", "outcome_unknown")
            or state == "outcome_unknown"
            and dispatch is None
            or diagnostic is not None
            and (state != "outcome_unknown" or dispatch is None)
        ):
            raise ValueError("oauth_direct_settlement_invalid")
    parent = reservation["consumer_binding"]
    if any(
        base[key] != expected
        for key, expected in {
            "invocation_id": reservation["invocation_id"],
            "selected_provider_id": parent["provider_id"],
            "selected_provider_plugin_id": parent["provider_plugin_id"],
            "selected_capability_name": parent["capability_name"],
            "capability_name": parent["capability_name"],
            "payload_persisted": False,
            "response_data_persisted": False,
        }.items()
    ):
        raise ValueError("oauth_direct_trace_invalid")
    return bounded_value(
        dict(base)
        | {
            "schema_version": DIRECT_TRACE_VERSION,
            "invocation_state": state,
            "invocation_reason": _REASONS[state],
            "provider_error_type": None,
            "provider_error_reason": None,
            "response_error": None,
            DIRECT_TRACE_FIELD: {
                "reservation": reservation,
                "dispatch": dispatch,
                "settlement": settlement,
            },
        },
        maximum_bytes=24576,
    )


def parse_direct_resource_trace(value):
    value = record(value, CAPABILITY_INVOCATION_TRACE_PAYLOAD_FIELDS | {DIRECT_TRACE_FIELD})
    if type(value["schema_version"]) is not int or value["schema_version"] != DIRECT_TRACE_VERSION:
        raise ValueError("oauth_direct_trace_invalid")
    operation = record(value[DIRECT_TRACE_FIELD], ("reservation", "dispatch", "settlement"))
    # Validate ordinary metadata with its unchanged v1 parser, then reconstruct
    # the exact closed stage. No caller-supplied reason or response enters it.
    base = {key: item for key, item in value.items() if key != DIRECT_TRACE_FIELD}
    base.update(schema_version=1, invocation_state="unavailable")
    expected = direct_resource_trace(base, **operation)
    if expected != value:
        raise ValueError("oauth_direct_trace_invalid")
    return expected
