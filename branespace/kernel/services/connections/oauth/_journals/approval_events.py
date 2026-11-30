"""Introducing and subsequent facts for the two non-interchangeable reviews."""

from __future__ import annotations

from .._authorization.ceremony_approvals import CEREMONY_MAX_BYTES, OAuthCeremonyApproval
from .._discovery.approvals import OAuthMetadataDiscoveryApproval, _transition_payload
from .._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
    identity,
    record,
    value_digest,
)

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
    if type(replacement) not in (OAuthMetadataDiscoveryApproval, OAuthCeremonyApproval) or (
        current is not None and type(current) is not type(replacement)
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
    return bounded_value(payload, maximum_bytes=CEREMONY_MAX_BYTES + 16384)


def replay_approval_event(current, event_type, payload):
    if event_type != APPROVAL_TRANSITIONED_EVENT or (
        current is not None
        and type(current) not in (OAuthMetadataDiscoveryApproval, OAuthCeremonyApproval)
    ):
        _invalid()
    value = record(
        bounded_value(payload, maximum_bytes=CEREMONY_MAX_BYTES + 16384), APPROVAL_EVENT_FIELDS
    )
    identity(value["subject_id"])
    approval_type = {
        "metadata_discovery": OAuthMetadataDiscoveryApproval,
        "browser_ceremony": OAuthCeremonyApproval,
    }.get(value["phase"])
    if approval_type is None or (current is not None and type(current) is not approval_type):
        _invalid()
    if approval_type is OAuthMetadataDiscoveryApproval:
        bounded_value(payload, maximum_bytes=65536)
    incoming = approval_type(value["approval_record"])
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
        # Incoming already passed the complete concrete review validator above.
        # Derive the legal successor with the same transition rule and compare
        # every field, without validating an identical second copy of its large
        # nested discovery/registration evidence. Nothing survives this replay.
        expected = _transition_payload(
            current,
            current,
            successor=value["to_state"],
            presenter_proof_digest=(
                value["presenter_proof_digest"]
                if value["to_state"] in ("approved", "denied")
                else None
            ),
        )
        expected = bounded_value(
            expected,
            maximum_bytes=CEREMONY_MAX_BYTES if approval_type is OAuthCeremonyApproval else 32768,
        )
        # Canonical equality also distinguishes booleans from integers in the
        # predecessor; ordinary Python container equality would conflate them.
        if value_digest(incoming.payload["schema_id"], expected) != value["record_digest"]:
            _invalid()
    return incoming


def _operation_approval(approvals, operation_id, phase=None):
    return next(
        (
            a
            for a in reversed(tuple(approvals))
            if a.payload["operation_id"] == operation_id
            and (phase is None or a.payload["phase"] == phase)
        ),
        None,
    )


def operation_authority(approvals, operation, binding, *, _replay_approval_digests=None):
    if operation.state.kind == "refresh":
        return next(
            (
                a
                for a in approvals
                if binding is not None
                and _approval_digest(a, _replay_approval_digests)
                == binding["ceremony_approval_digest"]
            ),
            None,
        )
    return _operation_approval(approvals, operation.record.payload["operation_id"])


def _approval_digest(approval, replay_digests):
    if replay_digests is not None:
        cached = replay_digests.get(approval.payload["approval_id"])
        if cached is not None and cached[0] is approval:
            return cached[1]
    return approval.digest
