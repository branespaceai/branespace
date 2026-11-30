"""Dedicated metadata invocation, exact scope and seal; parsing grants no authority."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest

from .._operation_records.events import OAuthOperationSnapshot
from .._protocol.effects import (
    OAUTH_METADATA_READ,
    OAUTH_STEWARD_PLUGIN_ID,
    OAuthMetadataReadRequest,
)
from .._protocol.endpoints import canonical_oauth_endpoint
from .._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    value_digest,
)
from .approvals import OAuthMetadataDiscoveryApproval

INVOCATION_SCHEMA_ID = "connection.authorization.oauth.effect_invocation.v1"
METADATA_SCOPE_SCHEMA_ID = "connection.authorization.oauth.metadata.scope.v1"
METADATA_SEAL_SCHEMA_ID = "connection.authorization.oauth.metadata.operation_seal.v1"
EFFECT_OPERATION_RELATION = "connection.authorization.oauth.effect.operation.v1"
INITIATOR_FIELDS = frozenset(("schema_id", "actor_id", "origin"))
SCOPE_FIELDS = frozenset(
    (
        "operation_id",
        "authorization_id",
        "lease_generation",
        "approval_id",
        "approval_record_digest",
        "metadata_role",
        "read_number",
        "source_uri_digest",
        "network_policy_id",
        "network_policy_digest",
        "discovery_rules_id",
        "maximum_reads",
    )
)
SERVER_SCOPE_FIELDS = SCOPE_FIELDS | {
    "protected_resource_metadata_digest",
    "authorization_server_candidates_digest",
    "registration_issuer_digest",
}
INVOCATION_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "effect_id",
        "operation_id",
        "authorization_id",
        "operation_revision",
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
        "authority_scope",
        "authority_scope_digest",
        "operation_seal_schema_id",
        "operation_seal_digest",
        "deadline_epoch_ms",
        "nonce",
    )
)
SEAL_EXCLUDED = frozenset(
    (
        "schema_id",
        "schema_version",
        "authority_scope",
        "operation_seal_schema_id",
        "operation_seal_digest",
    )
)


def _invalid():
    raise OAuthContractValidationError("oauth_metadata_effect_invalid")


def _positive(value):
    if type(value) is not int or not 1 <= value < 2**63:
        _invalid()


def metadata_source_digest(metadata_role, source_uri):
    if metadata_role not in ("protected_resource", "authorization_server") or (
        canonical_oauth_endpoint(source_uri) != source_uri
    ):
        _invalid()
    return value_digest(
        "connection.authorization.oauth.metadata_source.v1",
        {"metadata_role": metadata_role, "source_uri": source_uri},
    )


def metadata_operation_seal(value):
    return value_digest(
        METADATA_SEAL_SCHEMA_ID,
        {field: value[field] for field in INVOCATION_FIELDS - SEAL_EXCLUDED},
    )


def validate_effect_identity(value, *, package, scope_schema_id, seal_schema_id, fields):
    """Common fixed package/provider identity; caller-specific authority is checked separately."""
    v = record(bounded_value(value, maximum_bytes=16384), fields)
    from .._protocol.effects import RECORDED_PRE_AMENDMENT_CONTRACTS

    if v["contract_digest"] not in (
        package.contract_digest,
        RECORDED_PRE_AMENDMENT_CONTRACTS.get(package.effect_kind, package.contract_digest),
    ):
        _invalid()
    fixed = {
        "schema_id": INVOCATION_SCHEMA_ID,
        "schema_version": 1,
        "capability_name": package.capability_name,
        "provider_id": package.provider_id,
        "provider_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
        "contract_steward_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
        "contract_id": package.contract_id,
        "risk_class": package.risk_class,
        "authority_scope_schema_id": scope_schema_id,
        "operation_seal_schema_id": seal_schema_id,
    }
    if type(v["schema_version"]) is not int or any(v[k] != x for k, x in fixed.items()):
        _invalid()
    for field in ("effect_id", "operation_id", "authorization_id"):
        identity(v[field])
    for field in ("operation_revision", "lease_generation", "deadline_epoch_ms"):
        _positive(v[field])
    for field in (
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "authority_scope_digest",
        "operation_seal_digest",
    ):
        digest(v[field])
    return v


def validate_operator_effect(value, *, package, scope_schema_id, seal_schema_id):
    v = validate_effect_identity(
        value,
        package=package,
        scope_schema_id=scope_schema_id,
        seal_schema_id=seal_schema_id,
        fields=INVOCATION_FIELDS,
    )
    initiator = record(v["initiator"], INITIATOR_FIELDS)
    if (
        initiator["schema_id"] != "connection.authorization.oauth.initiator.v1"
        or initiator["actor_id"] != "local.node.operator"
        or initiator["origin"] not in ("local.cli", "local.http")
    ):
        _invalid()
    return v


@dataclass(frozen=True, slots=True, repr=False)
class OAuthMetadataEffect:
    payload: object

    def __post_init__(self):
        v = validate_operator_effect(
            self.payload,
            package=OAUTH_METADATA_READ,
            scope_schema_id=METADATA_SCOPE_SCHEMA_ID,
            seal_schema_id=METADATA_SEAL_SCHEMA_ID,
        )
        if not isinstance(v["authority_scope"], Mapping):
            _invalid()
        fields = (
            SERVER_SCOPE_FIELDS
            if v["authority_scope"].get("metadata_role") == "authorization_server"
            else SCOPE_FIELDS
        )
        s = record(v["authority_scope"], fields)
        identity(s["approval_id"])
        for field in ("approval_record_digest", "source_uri_digest", "network_policy_digest"):
            digest(s[field])
        for field in fields - SCOPE_FIELDS:
            digest(s[field])
        if (
            any(
                s[k] != v[k] or type(s[k]) is not type(v[k])
                for k in ("operation_id", "authorization_id", "lease_generation")
            )
            or type(s["read_number"]) is not int
            or (s["metadata_role"], s["read_number"])
            not in (("protected_resource", 1), ("authorization_server", 2))
            or type(s["maximum_reads"]) is not int
            or s["maximum_reads"] not in (2, 6)
            or s["network_policy_id"] != "oauth_public_strict.v1"
            or s["discovery_rules_id"] != "connection.authorization.oauth.standard_discovery.v1"
            or scoped_authority_scope_digest(s) != v["authority_scope_digest"]
            or metadata_operation_seal(v) != v["operation_seal_digest"]
        ):
            _invalid()
        object.__setattr__(self, "payload", bounded_value(v, maximum_bytes=16384))
        _ = self.request  # The frozen seven-field package also validates deadline and nonce.

    @property
    def digest(self):
        return value_digest(INVOCATION_SCHEMA_ID, self.payload)

    @property
    def request(self):
        return OAuthMetadataReadRequest(
            {
                "schema_version": 1,
                "effect_kind": "metadata",
                **{
                    f: self.payload[f]
                    for f in (
                        "operation_id",
                        "authority_scope_digest",
                        "operation_seal_digest",
                        "deadline_epoch_ms",
                        "nonce",
                    )
                },
            }
        )

    def require_parents(self, operation, approval):
        if (
            type(operation) is not OAuthOperationSnapshot
            or type(approval) is not OAuthMetadataDiscoveryApproval
        ):
            _invalid()
        v, s, o, a = (
            self.payload,
            self.payload["authority_scope"],
            operation.record.payload,
            approval.payload,
        )
        p = a["parents"]
        if (
            operation.state.stage != "discovering"
            or operation.state.revision != v["operation_revision"]
            or a["state"] != "consumed"
            or any(v[k] != o[k] for k in ("operation_id", "authorization_id", "lease_generation"))
            or any(v[k] != a[k] for k in ("operation_id", "authorization_id"))
            or v["initiator"]["origin"] != a["presenter_origin"]
            or s["approval_id"] != a["approval_id"]
            or s["approval_record_digest"] != approval.digest
            or any(
                s[k] != p[k]
                for k in (
                    "network_policy_id",
                    "network_policy_digest",
                    "discovery_rules_id",
                    "maximum_reads",
                )
            )
            or s["source_uri_digest"] != p[s["metadata_role"] + "_candidate_digest"]
            or (
                s["metadata_role"] == "authorization_server"
                and s["registration_issuer_digest"] != p["registration_issuer_digest"]
            )
            or v["deadline_epoch_ms"] > min(o["deadline_epoch_ms"], a["deadline_epoch_ms"])
        ):
            _invalid()
