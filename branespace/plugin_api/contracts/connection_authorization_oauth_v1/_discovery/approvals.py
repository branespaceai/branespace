"""Closed first-phase review metadata, with no endpoints or remote documents.

Constructing or replaying this value is not presenter consent. The host must
validate its exact current parents and trusted decision before persistence.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.external_authorizations.approvals import ExternalApprovalState
from branespace.kernel.domain.substrate.connections import validate_connection_id

from .._operation_records.operations import positive_integer
from .._protocol.profile import STANDARD_OAUTH_AUTHORIZATION_PROFILE
from .._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    value_digest,
)
from .adapters import OAuthPublicMetadataAdapter

OAUTH_METADATA_DISCOVERY_APPROVAL_SCHEMA_ID = (
    "connection.authorization.oauth.metadata_discovery_approval.v1"
)
ADAPTER_SELECTION_SCHEMA_ID = "connection.authorization.oauth.adapter_selection.v1"
ADAPTER_CHOICE_FIELDS = frozenset(
    (
        "descriptor_record",
        "descriptor_digest",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "option_id",
    )
)
DISCOVERY_PARENT_FIELDS = frozenset(
    (
        "connection_id",
        "connection_revision",
        "connection_binding_digest",
        "connection_type_id",
        "connection_type_declaration_digest",
        "authorization_profile_id",
        "authorization_profile_digest",
        "registration_selection_id",
        "registration_selection_digest",
        "registration_id",
        "registration_record_digest",
        "registration_issuer_digest",
        "protected_resource_digest",
        "resource_indicator_digest",
        "resource_endpoint_binding_digest",
        "protected_resource_candidate_digest",
        "authorization_server_candidate_digest",
        "discovery_rules_id",
        "network_policy_id",
        "network_policy_digest",
        "maximum_reads",
        "adapter_choice",
        "adapter_selection_digest",
    )
)
APPROVAL_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "approval_id",
        "operation_id",
        "authorization_id",
        "phase",
        "state",
        "revision",
        "parents",
        "presenter_origin",
        "presenter_session_id",
        "presenter_proof_digest",
        "challenge_id",
        "trusted_rendering_digest",
        "options_snapshot_id",
        "options_snapshot_digest",
        "nonce",
        "issued_at_epoch_ms",
        "deadline_epoch_ms",
    )
)


def _invalid():
    raise OAuthContractValidationError("oauth_discovery_approval_invalid")


def _parents(value):
    parents = record(value, DISCOVERY_PARENT_FIELDS)
    for field in ("registration_selection_id", "registration_id"):
        identity(parents[field])
    validate_connection_id(parents["connection_id"])
    for field in DISCOVERY_PARENT_FIELDS:
        if field.endswith("_digest"):
            digest(parents[field])
    positive_integer(parents["connection_revision"])
    adapter = record(parents["adapter_choice"], ADAPTER_CHOICE_FIELDS)
    descriptor = OAuthPublicMetadataAdapter(adapter["descriptor_record"])
    for field in ("descriptor_digest", "activated_manifest_digest", "runtime_artifact_revision"):
        digest(adapter[field])
    identity(adapter["option_id"])
    profile = STANDARD_OAUTH_AUTHORIZATION_PROFILE
    if (
        descriptor.digest != adapter["descriptor_digest"]
        or parents["adapter_selection_digest"] != value_digest(ADAPTER_SELECTION_SCHEMA_ID, adapter)
        or parents["authorization_profile_id"] != profile.payload["schema_id"]
        or parents["authorization_profile_digest"] != profile.digest
        or any(
            descriptor.payload[field] != parents[field]
            for field in (
                "connection_type_id",
                "connection_type_declaration_digest",
                "authorization_profile_id",
                "authorization_profile_digest",
            )
        )
        or parents["discovery_rules_id"] != "connection.authorization.oauth.standard_discovery.v1"
        or parents["network_policy_id"] != "oauth_public_strict.v1"
        or type(parents["maximum_reads"]) is not int
        or parents["maximum_reads"] not in (2, 6)
    ):
        _invalid()


def validate_approval_header(value, *, schema_id, phase):
    """The two concrete reviews share identity, presenter and lifetime rules only."""
    for field in (
        "approval_id",
        "operation_id",
        "authorization_id",
        "challenge_id",
        "options_snapshot_id",
    ):
        identity(value[field])
    for field in ("trusted_rendering_digest", "options_snapshot_digest"):
        digest(value[field])
    for field in ("issued_at_epoch_ms", "deadline_epoch_ms"):
        positive_integer(value[field])
    state = ExternalApprovalState(value["state"], value["revision"])
    if (
        value["schema_id"] != schema_id
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or value["phase"] != phase
        or not 0 < value["deadline_epoch_ms"] - value["issued_at_epoch_ms"] <= 120_000
        or type(value["nonce"]) is not str
        or re.fullmatch(r"[0-9a-f]{64}", value["nonce"]) is None
        or value["approval_id"] in (value["operation_id"], value["authorization_id"])
        or value["operation_id"] == value["authorization_id"]
    ):
        _invalid()
    if value["presenter_origin"] == "local.cli":
        if value["presenter_session_id"] is not None or value["presenter_proof_digest"] is not None:
            _invalid()
    elif value["presenter_origin"] == "local.http":
        identity(value["presenter_session_id"])
        if state.state in ("approved", "consumed", "denied") or state.revision == 3:
            digest(value["presenter_proof_digest"])
        elif value["presenter_proof_digest"] is not None:
            _invalid()
    else:
        _invalid()


def transition_approval(current, expected, successor, presenter_proof_digest):
    return type(current)(_transition_payload(current, expected, successor, presenter_proof_digest))


def _transition_payload(current, expected, successor, presenter_proof_digest):
    """Derive exact successor fields; construction/replay validates the full result."""
    if type(expected) is not type(current) or expected != current:
        _invalid()
    state = current.state.transition(expected=expected.state, successor=successor)
    if successor not in ("approved", "denied") and presenter_proof_digest is not None:
        _invalid()
    return dict(
        current.payload,
        state=state.state,
        revision=state.revision,
        presenter_proof_digest=(
            presenter_proof_digest
            if successor in ("approved", "denied")
            else current.payload["presenter_proof_digest"]
        ),
    )


@dataclass(frozen=True, slots=True, repr=False)
class OAuthMetadataDiscoveryApproval:
    payload: Mapping

    def __post_init__(self):
        value = record(bounded_value(self.payload, maximum_bytes=32768), APPROVAL_FIELDS)
        validate_approval_header(
            value, schema_id=OAUTH_METADATA_DISCOVERY_APPROVAL_SCHEMA_ID, phase="metadata_discovery"
        )
        _parents(value["parents"])
        object.__setattr__(self, "payload", bounded_value(value, maximum_bytes=32768))

    @property
    def digest(self):
        return value_digest(OAUTH_METADATA_DISCOVERY_APPROVAL_SCHEMA_ID, self.payload)

    @property
    def state(self):
        return ExternalApprovalState(self.payload["state"], self.payload["revision"])

    def transition(self, *, expected, successor, presenter_proof_digest=None):
        return transition_approval(self, expected, successor, presenter_proof_digest)
