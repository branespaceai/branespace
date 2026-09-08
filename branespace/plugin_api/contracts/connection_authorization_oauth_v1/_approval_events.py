"""Introducing and subsequent first-phase review facts, independently replayed."""

from __future__ import annotations

from ._approvals import OAuthMetadataDiscoveryApproval
from ._values import OAuthContractValidationError, bounded_value, identity, record

APPROVAL_EVENT_SOURCE = "kernel.connection_authorizations.oauth"
APPROVAL_TRANSITIONED_EVENT = "kernel.connection_authorization.oauth.approval.transitioned"
APPROVAL_EVENT_FIELDS = frozenset(
    (
        "schema_version",
        "subject_id",
        "revision",
        "expected_revision",
        "approval_id",
        "operation_id",
        "authorization_id",
        "phase",
        "from_state",
        "to_state",
        "approval_record",
        "record_digest",
        "presenter_proof_digest",
    )
)


def _invalid():
    raise OAuthContractValidationError("oauth_approval_event_invalid")


def approval_event(current, replacement):
    if type(replacement) is not OAuthMetadataDiscoveryApproval or (
        current is not None and type(current) is not OAuthMetadataDiscoveryApproval
    ):
        _invalid()
    value = replacement.payload
    payload = {
        "schema_version": 1,
        "subject_id": value["approval_id"],
        "revision": value["revision"],
        "expected_revision": 0 if current is None else current.payload["revision"],
        **{
            field: value[field]
            for field in (
                "approval_id",
                "operation_id",
                "authorization_id",
                "phase",
                "presenter_proof_digest",
            )
        },
        "from_state": None if current is None else current.payload["state"],
        "to_state": value["state"],
        "approval_record": value,
        "record_digest": replacement.digest,
    }
    replay_approval_event(current, APPROVAL_TRANSITIONED_EVENT, payload)
    return bounded_value(payload, maximum_bytes=65536)


def replay_approval_event(current, event_type, payload):
    if event_type != APPROVAL_TRANSITIONED_EVENT or (
        current is not None and type(current) is not OAuthMetadataDiscoveryApproval
    ):
        _invalid()
    value = record(bounded_value(payload, maximum_bytes=65536), APPROVAL_EVENT_FIELDS)
    identity(value["subject_id"])
    incoming = OAuthMetadataDiscoveryApproval(value["approval_record"])
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or type(value["revision"]) is not int
        or type(value["expected_revision"]) is not int
        or value["expected_revision"] != (0 if current is None else current.payload["revision"])
        or value["subject_id"] != incoming.payload["approval_id"]
        or value["record_digest"] != incoming.digest
        or any(
            value[field] != incoming.payload[field]
            for field in (
                "approval_id",
                "operation_id",
                "authorization_id",
                "phase",
                "revision",
                "presenter_proof_digest",
            )
        )
        or value["to_state"] != incoming.payload["state"]
        or value["from_state"] != (None if current is None else current.payload["state"])
    ):
        _invalid()
    if current is None:
        if incoming.payload["state"] != "prepared" or incoming.payload["revision"] != 1:
            _invalid()
    else:
        expected = current.transition(
            expected=current,
            successor=value["to_state"],
            presenter_proof_digest=(
                value["presenter_proof_digest"]
                if value["to_state"] in ("approved", "denied")
                else None
            ),
        )
        if expected != incoming:
            _invalid()
    return incoming
