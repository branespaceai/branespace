"""Closed operation facts; replay validates the full original reservation intent."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationOperationState,
)

from ._operations import OAuthAuthorizationOperation
from ._values import OAuthContractValidationError, bounded_value, digest, identity, record

OPERATION_EVENT_SOURCE = "kernel.connection_authorizations.oauth"
_PREFIX = "kernel.connection_authorization.oauth."
OPERATION_RESERVED_EVENT = _PREFIX + "operation.reserved"
OPERATION_STAGED_EVENT = _PREFIX + "operation.staged"
OPERATION_SETTLED_EVENT = _PREFIX + "operation.settled"
OPERATION_EVENTS = (OPERATION_RESERVED_EVENT, OPERATION_STAGED_EVENT, OPERATION_SETTLED_EVENT)
_BASE = frozenset(
    (
        "schema_version",
        "subject_id",
        "revision",
        "expected_revision",
        "operation_id",
        "authorization_id",
        "lease_generation",
    )
)
RESERVATION_COORDINATES = frozenset(
    (
        "connection_id",
        "operation_kind",
        "predecessor_state",
        "expected_connection_revision",
        "expected_authorization_revision",
        "owner_digest",
        "request_commitment_digest",
        "deadline_epoch_ms",
    )
)
OPERATION_EVENT_FIELDS = {
    OPERATION_RESERVED_EVENT: _BASE
    | RESERVATION_COORDINATES
    | {"operation_record", "record_digest"},
    OPERATION_STAGED_EVENT: _BASE | {"from_stage", "to_stage", "stage_commitment_digest"},
    OPERATION_SETTLED_EVENT: _BASE | {"outcome", "diagnostic_code", "settlement_evidence_digest"},
}
PRE_EXCHANGE_DIAGNOSTICS = frozenset(
    (
        "cancelled",
        "denied",
        "expired",
        "parents_changed",
        "discovery_failed",
        "interrupted_before_exchange",
    )
)


def _invalid():
    raise OAuthContractValidationError("oauth_operation_event_invalid")


@dataclass(frozen=True, slots=True)
class OAuthOperationSnapshot:
    record: OAuthAuthorizationOperation
    state: ExternalAuthorizationOperationState

    def __post_init__(self):
        if (
            type(self.record) is not OAuthAuthorizationOperation
            or type(self.state) is not ExternalAuthorizationOperationState
            or self.state.kind != self.record.payload["operation_kind"]
        ):
            _invalid()


def _base(operation, revision):
    value = operation.payload
    return {
        "schema_version": 1,
        "subject_id": value["operation_id"],
        "revision": revision,
        "expected_revision": revision - 1,
        **{
            field: value[field]
            for field in ("operation_id", "authorization_id", "lease_generation")
        },
    }


def operation_reserved_event(operation):
    if type(operation) is not OAuthAuthorizationOperation:
        _invalid()
    payload = _base(operation, 1) | {
        **{field: operation.payload[field] for field in RESERVATION_COORDINATES},
        "operation_record": operation.payload,
        "record_digest": operation.digest,
    }
    replay_operation_event(None, OPERATION_RESERVED_EVENT, payload)
    return bounded_value(payload, maximum_bytes=16384)


def operation_staged_event(current, *, successor, commitment_digest):
    if type(current) is not OAuthOperationSnapshot:
        _invalid()
    payload = _base(current.record, current.state.revision + 1) | {
        "from_stage": current.state.stage,
        "to_stage": successor,
        "stage_commitment_digest": commitment_digest,
    }
    replay_operation_event(current, OPERATION_STAGED_EVENT, payload)
    return bounded_value(payload, maximum_bytes=16384)


def operation_settled_event(current, *, outcome, diagnostic_code, evidence_digest):
    if type(current) is not OAuthOperationSnapshot:
        _invalid()
    payload = _base(current.record, current.state.revision + 1) | {
        "outcome": outcome,
        "diagnostic_code": diagnostic_code,
        "settlement_evidence_digest": evidence_digest,
    }
    replay_operation_event(current, OPERATION_SETTLED_EVENT, payload)
    return bounded_value(payload, maximum_bytes=16384)


def replay_operation_event(current, event_type, payload):
    if event_type not in OPERATION_EVENTS or (
        current is not None and type(current) is not OAuthOperationSnapshot
    ):
        _invalid()
    value = record(bounded_value(payload, maximum_bytes=16384), OPERATION_EVENT_FIELDS[event_type])
    for field in ("subject_id", "operation_id", "authorization_id"):
        identity(value[field])
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or type(value["revision"]) is not int
        or type(value["expected_revision"]) is not int
        or type(value["lease_generation"]) is not int
        or value["expected_revision"] != (0 if current is None else current.state.revision)
        or value["revision"] != value["expected_revision"] + 1
        or value["subject_id"] != value["operation_id"]
    ):
        _invalid()
    if current is None:
        if event_type != OPERATION_RESERVED_EVENT:
            _invalid()
        operation = OAuthAuthorizationOperation(value["operation_record"])
        if operation.digest != value["record_digest"] or any(
            value[field] != operation.payload[field]
            for field in RESERVATION_COORDINATES
            | {"operation_id", "authorization_id", "lease_generation"}
        ):
            _invalid()
        return OAuthOperationSnapshot(
            operation, ExternalAuthorizationOperationState(operation.payload["operation_kind"])
        )
    if any(
        value[field] != current.record.payload[field]
        for field in (
            "operation_id",
            "authorization_id",
            "lease_generation",
        )
    ):
        _invalid()
    if event_type == OPERATION_STAGED_EVENT:
        digest(value["stage_commitment_digest"])
        if value["from_stage"] != current.state.stage:
            _invalid()
        state = current.state.advance(expected=current.state, successor=value["to_stage"])
    elif event_type == OPERATION_SETTLED_EVENT:
        digest(value["settlement_evidence_digest"])
        # This implemented record variant admits pre-exchange settlement only.
        # Credential mutation requires its separate validation/custody evidence.
        if (
            value["outcome"] != "no_effect"
            or current.state.kind not in ("authorize", "reauthorize")
            or current.state.stage
            not in (
                "reserved",
                "discovery_approval",
                "discovering",
                "ceremony_approval",
                "pending_callback",
            )
            or type(value["diagnostic_code"]) is not str
            or value["diagnostic_code"] not in PRE_EXCHANGE_DIAGNOSTICS
        ):
            _invalid()
        state = current.state.settle(expected=current.state, outcome=value["outcome"])
    else:
        _invalid()
    return OAuthOperationSnapshot(current.record, state)
