"""Full metadata invocation and trace facts, with exact one-use replay."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.external_authorizations.effects import ExternalEffectState

from .._authorization.ceremony_effects import OAuthCeremonyEffect, OAuthPendingAttempt
from .._authorization.refresh import OAuthRefreshEffect
from .._discovery.issuer_candidates import OAuthAuthorizationServerCandidates
from .._discovery.metadata_effects import OAuthMetadataEffect
from .._protocol.effects import OAUTH_BROWSER_LAUNCH, OAUTH_CODE_EXCHANGE, OAUTH_TOKEN_REFRESH
from .._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    value_digest,
)

TRACE_SCHEMA_ID = "connection.authorization.oauth.effect_trace.v1"
_PREFIX = "kernel.connection_authorization.oauth.effect."
EFFECT_RESERVED_EVENT, EFFECT_DISPATCHED_EVENT, EFFECT_TRACED_EVENT = (
    _PREFIX + suffix for suffix in ("reserved", "dispatched", "traced")
)
_BASE = frozenset(
    (
        "schema_version",
        "subject_id",
        "revision",
        "expected_revision",
        "effect_id",
        "operation_id",
        "authorization_id",
        "lease_generation",
    )
)
EFFECT_EVENT_FIELDS = {
    EFFECT_RESERVED_EVENT: _BASE | {"invocation_record", "invocation_digest"},
    EFFECT_DISPATCHED_EVENT: _BASE | {"invocation_digest", "request_digest"},
    EFFECT_TRACED_EVENT: _BASE | {"trace_record", "trace_record_digest"},
}
SERVER_RESERVED_FIELDS = EFFECT_EVENT_FIELDS[EFFECT_RESERVED_EVENT] | {
    "authorization_server_candidates_record",
    "authorization_server_candidates_digest",
}
CEREMONY_RESERVED_FIELDS = EFFECT_EVENT_FIELDS[EFFECT_RESERVED_EVENT] | {
    "pending_record",
    "pending_record_digest",
}
TRACE_COORDINATES = frozenset(
    (
        "effect_id",
        "operation_id",
        "authorization_id",
        "lease_generation",
        "initiator",
        "capability_name",
        "provider_id",
        "provider_plugin_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "risk_class",
        "authority_scope_schema_id",
        "authority_scope_digest",
        "operation_seal_schema_id",
        "operation_seal_digest",
    )
)
TRACE_FIELDS = TRACE_COORDINATES | {
    "schema_id",
    "schema_version",
    "invocation_digest",
    "dispatch_classification",
    "terminal_state",
    "private_result_commitment_digest",
    "diagnostic_code",
    "payload_persisted",
    "response_data_persisted",
}
FAILURE_DIAGNOSTICS = frozenset(
    (
        "metadata_transport_unavailable",
        "metadata_provider_failed",
        "parents_changed",
        "expired",
        "interrupted",
    )
)


def _invalid():
    raise OAuthContractValidationError("oauth_metadata_effect_event_invalid")


@dataclass(frozen=True, slots=True)
class OAuthMetadataEffectSnapshot:
    record: OAuthMetadataEffect | OAuthCeremonyEffect | OAuthRefreshEffect
    state: ExternalEffectState
    trace: object = None
    candidates: OAuthAuthorizationServerCandidates | None = None
    pending: OAuthPendingAttempt | None = None

    def __post_init__(self):
        if (
            type(self.record) not in (OAuthMetadataEffect, OAuthCeremonyEffect, OAuthRefreshEffect)
            or type(self.state) is not ExternalEffectState
            or (self.state.stage == "traced") != (self.trace is not None)
        ):
            _invalid()
        if self.trace is not None:
            object.__setattr__(self, "trace", validate_trace(self.record, self.state, self.trace))
        if type(self.record) is OAuthCeremonyEffect:
            if (
                type(self.pending) is not OAuthPendingAttempt
                or self.candidates is not None
                or self.pending.digest
                != self.record.payload["authority_scope"]["pending_record_digest"]
            ):
                _invalid()
        elif self.pending is not None:
            _invalid()
        if self.record.payload["authority_scope"].get("metadata_role") == "authorization_server":
            if type(self.candidates) is not OAuthAuthorizationServerCandidates:
                _invalid()
            self.candidates.require_invocation(self.record)
        elif self.candidates is not None:
            _invalid()


def trace_coordinates(invocation):
    return (
        (TRACE_COORDINATES - {"initiator"}) | {"caller_plugin_id"}
        if type(invocation) is OAuthRefreshEffect
        else TRACE_COORDINATES
    )


def _token_mutation(invocation):
    return type(invocation) is OAuthRefreshEffect or (
        type(invocation) is OAuthCeremonyEffect and invocation.kind == "code_exchange"
    )


def validate_trace(invocation, state, value):
    coordinates = trace_coordinates(invocation)
    v = record(
        bounded_value(value, maximum_bytes=16384), (TRACE_FIELDS - TRACE_COORDINATES) | coordinates
    )
    if (
        v["schema_id"] != TRACE_SCHEMA_ID
        or type(v["schema_version"]) is not int
        or v["schema_version"] != 1
        or any(
            v[k] != invocation.payload[k] or type(v[k]) is not type(invocation.payload[k])
            for k in coordinates
        )
        or v["invocation_digest"] != invocation.digest
        or v["payload_persisted"] is not False
        or v["response_data_persisted"] is not False
        or v["dispatch_classification"]
        != ("possibly_dispatched" if state.dispatched else "not_dispatched")
    ):
        _invalid()
    if v["terminal_state"] == "succeeded":
        digest(v["private_result_commitment_digest"])
        if not state.dispatched or v["diagnostic_code"] is not None:
            _invalid()
    elif v["terminal_state"] in ("failed", "outcome_unknown"):
        allowed = (
            FAILURE_DIAGNOSTICS
            if type(invocation) is OAuthMetadataEffect
            else {
                "browser_launch_failed",
                "token_transport_unavailable",
                "token_provider_failed",
                "parents_changed",
                "expired",
                "interrupted",
            }
        )
        if (
            v["private_result_commitment_digest"] is not None
            or type(v["diagnostic_code"]) is not str
            or v["diagnostic_code"] not in allowed
            or (
                v["terminal_state"] == "outcome_unknown"
                and (not state.dispatched or not _token_mutation(invocation))
            )
            or (
                _token_mutation(invocation)
                and state.dispatched
                and v["terminal_state"] != "outcome_unknown"
            )
        ):
            _invalid()
    else:
        _invalid()
    return bounded_value(v, maximum_bytes=16384)


def trace_record(current, *, result_commitment_digest=None, diagnostic_code=None):
    if type(current) is not OAuthMetadataEffectSnapshot or current.state.stage == "traced":
        _invalid()
    return validate_trace(
        current.record,
        current.state,
        {
            "schema_id": TRACE_SCHEMA_ID,
            "schema_version": 1,
            **{f: current.record.payload[f] for f in trace_coordinates(current.record)},
            "invocation_digest": current.record.digest,
            "dispatch_classification": "possibly_dispatched"
            if current.state.dispatched
            else "not_dispatched",
            "terminal_state": "succeeded"
            if result_commitment_digest is not None
            else (
                "outcome_unknown"
                if _token_mutation(current.record) and current.state.dispatched
                else "failed"
            ),
            "private_result_commitment_digest": result_commitment_digest,
            "diagnostic_code": diagnostic_code,
            "payload_persisted": False,
            "response_data_persisted": False,
        },
    )


def effect_event(invocation, current=None, *, trace=None, candidates=None, pending=None):
    if type(invocation) not in (OAuthMetadataEffect, OAuthCeremonyEffect, OAuthRefreshEffect) or (
        current is not None
        and (type(current) is not OAuthMetadataEffectSnapshot or current.record != invocation)
    ):
        _invalid()
    if candidates is not None and (
        current is not None or type(candidates) is not OAuthAuthorizationServerCandidates
    ):
        _invalid()
    if pending is not None and (current is not None or type(pending) is not OAuthPendingAttempt):
        _invalid()
    revision = 1 if current is None else current.state.revision + 1
    value = {
        "schema_version": 1,
        "subject_id": invocation.payload["effect_id"],
        "revision": revision,
        "expected_revision": revision - 1,
        **{
            f: invocation.payload[f]
            for f in ("effect_id", "operation_id", "authorization_id", "lease_generation")
        },
    }
    if trace is not None:
        kind = EFFECT_TRACED_EVENT
        value |= {
            "trace_record": trace,
            "trace_record_digest": value_digest(TRACE_SCHEMA_ID, trace),
        }
    elif current is None:
        kind = EFFECT_RESERVED_EVENT
        value |= {"invocation_record": invocation.payload, "invocation_digest": invocation.digest}
        if candidates is not None:
            value |= {
                "authorization_server_candidates_record": candidates.payload,
                "authorization_server_candidates_digest": candidates.digest,
            }
        if pending is not None:
            value |= {"pending_record": pending.payload, "pending_record_digest": pending.digest}
    else:
        kind = EFFECT_DISPATCHED_EVENT
        value |= {
            "invocation_digest": invocation.digest,
            "request_digest": invocation.request.digest,
        }
    replay_effect_event(current, kind, value)
    return kind, bounded_value(value, maximum_bytes=_event_limit(kind, value))


def _server_reservation(kind, payload):
    return (
        kind == EFFECT_RESERVED_EVENT
        and isinstance(payload, Mapping)
        and isinstance(payload.get("invocation_record"), Mapping)
        and isinstance(payload["invocation_record"].get("authority_scope"), Mapping)
        and payload["invocation_record"]["authority_scope"].get("metadata_role")
        == "authorization_server"
    )


def _event_limit(kind, payload):
    return 262144 if _server_reservation(kind, payload) else 32768


def replay_effect_event(current, event_type, payload):
    if event_type not in EFFECT_EVENT_FIELDS or (
        current is not None and type(current) is not OAuthMetadataEffectSnapshot
    ):
        _invalid()
    ceremony = (
        event_type == EFFECT_RESERVED_EVENT
        and isinstance(payload, Mapping)
        and isinstance(payload.get("invocation_record"), Mapping)
        and payload["invocation_record"].get("capability_name")
        in (OAUTH_BROWSER_LAUNCH.capability_name, OAUTH_CODE_EXCHANGE.capability_name)
    )
    fields = (
        CEREMONY_RESERVED_FIELDS
        if ceremony
        else (
            SERVER_RESERVED_FIELDS
            if _server_reservation(event_type, payload)
            else EFFECT_EVENT_FIELDS[event_type]
        )
    )
    v = record(bounded_value(payload, maximum_bytes=_event_limit(event_type, payload)), fields)
    for field in ("subject_id", "effect_id", "operation_id", "authorization_id"):
        identity(v[field])
    if (
        type(v["schema_version"]) is not int
        or v["schema_version"] != 1
        or type(v["revision"]) is not int
        or type(v["expected_revision"]) is not int
        or type(v["lease_generation"]) is not int
        or v["subject_id"] != v["effect_id"]
        or v["expected_revision"] != (0 if current is None else current.state.revision)
        or v["revision"] != v["expected_revision"] + 1
    ):
        _invalid()
    if current is None:
        if event_type != EFFECT_RESERVED_EVENT:
            _invalid()
        invocation = (
            OAuthCeremonyEffect
            if ceremony
            else (
                OAuthRefreshEffect
                if v["invocation_record"].get("capability_name")
                == OAUTH_TOKEN_REFRESH.capability_name
                else OAuthMetadataEffect
            )
        )(v["invocation_record"])
        if invocation.digest != v["invocation_digest"]:
            _invalid()
        state, trace, candidates = ExternalEffectState(), None, None
        pending = None
        if fields == SERVER_RESERVED_FIELDS:
            candidates = OAuthAuthorizationServerCandidates(
                v["authorization_server_candidates_record"]
            )
            if candidates.digest != v["authorization_server_candidates_digest"]:
                _invalid()
        if ceremony:
            pending = OAuthPendingAttempt(v["pending_record"])
            if pending.digest != v["pending_record_digest"]:
                _invalid()
    else:
        invocation = current.record
        candidates = current.candidates
        pending = current.pending
        trace = None
        if event_type == EFFECT_DISPATCHED_EVENT:
            if (
                v["invocation_digest"] != invocation.digest
                or v["request_digest"] != invocation.request.digest
            ):
                _invalid()
            state = current.state.dispatch(expected=current.state)
        elif event_type == EFFECT_TRACED_EVENT:
            state = current.state.finish(expected=current.state)
            trace = validate_trace(invocation, state, v["trace_record"])
            if value_digest(TRACE_SCHEMA_ID, trace) != v["trace_record_digest"]:
                _invalid()
        else:
            _invalid()
    if any(
        v[f] != invocation.payload[f]
        for f in ("effect_id", "operation_id", "authorization_id", "lease_generation")
    ):
        _invalid()
    return OAuthMetadataEffectSnapshot(invocation, state, trace, candidates, pending)
