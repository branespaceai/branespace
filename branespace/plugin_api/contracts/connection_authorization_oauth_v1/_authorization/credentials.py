"""Metadata-only complete-bundle validation, generation binding and pointer records."""

from dataclasses import dataclass

from .._operation_records.operations import positive_integer
from .._protocol.registration import _scopes
from .._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    value_digest,
)
from .ceremony_approvals import ceremony_allows_granted_scopes

BUNDLE_METADATA_SCHEMA_ID = "connection.authorization.oauth.credential_bundle_metadata.v1"
VALIDATION_SCHEMA_ID = "connection.authorization.oauth.credential_candidate.validation.v1"
BINDING_SCHEMA_ID = "connection.authorization.oauth.binding.v1"
POINTER_SCHEMA_ID = "connection.authorization.oauth.credential_pointer.v1"
_BUNDLE_FIELDS = {
    "schema_id",
    "schema_version",
    "authorization_id",
    "operation_id",
    "generation",
    "bundle_revision",
    "resource_indicator_digest",
    "granted_scopes",
    "refresh_available",
    "issued_at_epoch_ms",
    "expires_at_epoch_ms",
}
_PARENTS = (
    "connection_binding_digest",
    "connection_type_declaration_digest",
    "authorization_profile_digest",
    "registration_selection_digest",
    "registration_record_digest",
    "adapter_selection_digest",
    "protected_resource_metadata_digest",
    "authorization_server_candidates_digest",
    "authorization_server_metadata_digest",
    "issuer_selection_digest",
    "network_binding_digest",
    "resource_indicator_digest",
    "resource_endpoint_binding_digest",
    "bearer_response_guard_digest",
)


def _invalid():
    raise OAuthContractValidationError("oauth_credential_publication_invalid")


@dataclass(frozen=True, slots=True, repr=False)
class OAuthCredentialBundleMetadata:
    payload: object

    def __post_init__(self):
        payload = bounded_value(self.payload, maximum_bytes=16384)
        v = record(payload, _BUNDLE_FIELDS)
        if (
            v["schema_id"] != BUNDLE_METADATA_SCHEMA_ID
            or type(v["schema_version"]) is not int
            or v["schema_version"] != 1
            or type(v["refresh_available"]) is not bool
        ):
            _invalid()
        for k in ("authorization_id", "operation_id"):
            identity(v[k])
        for k in ("generation", "bundle_revision", "issued_at_epoch_ms", "expires_at_epoch_ms"):
            positive_integer(v[k])
        digest(v["resource_indicator_digest"])
        _scopes(v["granted_scopes"])
        if not 0 < v["expires_at_epoch_ms"] - v["issued_at_epoch_ms"] <= 86400000:
            _invalid()
        object.__setattr__(self, "payload", payload)

    @property
    def digest(self):
        return value_digest(BUNDLE_METADATA_SCHEMA_ID, self.payload)

    def require_parents(self, *, operation, approval, pending, custody):
        v, c = self.payload, custody.record
        pending.require_parents(operation, approval)
        if (
            c["bundle_kind"] != "credential"
            or any(
                v[k] != c[k]
                for k in ("authorization_id", "operation_id", "generation", "bundle_revision")
            )
            or v["resource_indicator_digest"] != pending.payload["resource_indicator_digest"]
            or not pending.payload["issued_at_epoch_ms"]
            <= v["issued_at_epoch_ms"]
            < pending.payload["deadline_epoch_ms"]
        ):
            _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class OAuthCredentialValidation:
    payload: object

    def __post_init__(self):
        v = record(
            bounded_value(self.payload, maximum_bytes=32768),
            {
                "schema_id",
                "schema_version",
                "authorization_id",
                "operation_id",
                "generation",
                "bundle_revision",
                "candidate_metadata",
                "candidate_metadata_digest",
                "operation_record_digest",
                "approval_record_digest",
                "pending_record_digest",
                "invocation_digest",
                "dispatch_commitment_digest",
                "private_result_commitment_digest",
                "custody_reservation_digest",
                "expected_authorization_revision",
                "expected_credential_revision",
                "lease_generation",
                "credential_mutation_fence_revision",
                "parent_bindings",
                "observed_at_epoch_ms",
                "currentness_observation_digest",
            },
        )
        candidate = OAuthCredentialBundleMetadata(v["candidate_metadata"])
        if (
            v["schema_id"] != VALIDATION_SCHEMA_ID
            or type(v["schema_version"]) is not int
            or v["schema_version"] != 1
            or v["candidate_metadata_digest"] != candidate.digest
        ):
            _invalid()
        for k in ("authorization_id", "operation_id", "generation", "bundle_revision"):
            if v[k] != candidate.payload[k] or type(v[k]) is not type(candidate.payload[k]):
                _invalid()
        for k, value in v.items():
            if k.endswith("_digest"):
                digest(value)
        parents = record(v["parent_bindings"], set(_PARENTS))
        for value in parents.values():
            digest(value)
        for k in (
            "expected_authorization_revision",
            "lease_generation",
            "credential_mutation_fence_revision",
            "observed_at_epoch_ms",
        ):
            positive_integer(v[k])
        positive_integer(v["expected_credential_revision"], zero=True)
        if v["currentness_observation_digest"] != value_digest(
            VALIDATION_SCHEMA_ID + ".currentness",
            {k: item for k, item in v.items() if k != "currentness_observation_digest"},
        ):
            _invalid()
        object.__setattr__(self, "payload", bounded_value(v, maximum_bytes=32768))

    @property
    def digest(self):
        return value_digest(VALIDATION_SCHEMA_ID, self.payload)

    @classmethod
    def from_parents(
        cls,
        *,
        candidate,
        operation,
        approval,
        effect,
        custody,
        authorization_revision,
        observed_at_epoch_ms,
        credential_revision=0,
    ):
        """Only the journal's private evidence participant can admit this proposal."""
        candidate.require_parents(
            operation=operation, approval=approval, pending=effect.pending, custody=custody
        )
        effect.record.require_parents(operation, approval, effect.pending)
        p, o, c = approval.payload["parents"], operation.record.payload, candidate.payload
        if (
            effect.record.kind != "code_exchange"
            or effect.state.stage != "traced"
            or effect.trace["terminal_state"] != "succeeded"
            or custody.state.status != "written"
            or operation.state.stage != "exchanging"
            or not ceremony_allows_granted_scopes(
                approval=approval, granted_scopes=c["granted_scopes"]
            )
            or not c["issued_at_epoch_ms"]
            <= observed_at_epoch_ms
            < min(c["expires_at_epoch_ms"], effect.record.payload["deadline_epoch_ms"])
            or authorization_revision != o["expected_authorization_revision"] + 1
        ):
            _invalid()
        v = {
            "schema_id": VALIDATION_SCHEMA_ID,
            "schema_version": 1,
            **{
                k: c[k]
                for k in ("authorization_id", "operation_id", "generation", "bundle_revision")
            },
            "candidate_metadata": c,
            "candidate_metadata_digest": candidate.digest,
            "operation_record_digest": operation.record.digest,
            "approval_record_digest": approval.digest,
            "pending_record_digest": effect.pending.digest,
            "invocation_digest": effect.record.digest,
            "dispatch_commitment_digest": effect.record.request.digest,
            "private_result_commitment_digest": effect.trace["private_result_commitment_digest"],
            "custody_reservation_digest": value_digest(
                "connection.authorization.oauth.custody.v1", custody.record
            ),
            "expected_authorization_revision": authorization_revision,
            "expected_credential_revision": credential_revision,
            "lease_generation": o["lease_generation"],
            "credential_mutation_fence_revision": o["lease_generation"],
            "parent_bindings": {
                k: (
                    p["network_binding"][k]
                    if k
                    in (
                        "protected_resource_metadata_digest",
                        "authorization_server_candidates_digest",
                        "authorization_server_metadata_digest",
                    )
                    else p[k]
                )
                for k in _PARENTS
            },
            "observed_at_epoch_ms": observed_at_epoch_ms,
        }
        v["currentness_observation_digest"] = value_digest(VALIDATION_SCHEMA_ID + ".currentness", v)
        return cls(v)

    def require_parents(self, **parents):
        expected = self.from_parents(
            candidate=OAuthCredentialBundleMetadata(self.payload["candidate_metadata"]),
            observed_at_epoch_ms=self.payload["observed_at_epoch_ms"],
            **parents,
        )
        if self != expected:
            _invalid()


def authorization_binding(*, validation, operation, approval):
    """Stable for a generation; expiry and rotating credential revision belong in its pointer."""
    v, p = validation.payload, approval.payload["parents"]
    return bounded_value(
        {
            "schema_id": BINDING_SCHEMA_ID,
            "schema_version": 1,
            "authorization_id": v["authorization_id"],
            "generation": v["generation"],
            "connection_id": operation.record.payload["connection_id"],
            "authorization_profile_id": p["authorization_profile_id"],
            "protected_resource": p["registration_record"]["protected_resource"],
            "issuer": p["registration_record"]["issuer"],
            "principal_digest": None,
            "granted_scopes": v["candidate_metadata"]["granted_scopes"],
            "parent_bindings": v["parent_bindings"],
            "ceremony_approval_digest": approval.digest,
        },
        maximum_bytes=16384,
    )


def credential_pointer(*, validation, binding):
    v = validation.payload
    return bounded_value(
        {
            "schema_id": POINTER_SCHEMA_ID,
            "schema_version": 1,
            **{
                k: v[k]
                for k in (
                    "authorization_id",
                    "generation",
                    "bundle_revision",
                    "candidate_metadata_digest",
                )
            },
            "binding_digest": value_digest(BINDING_SCHEMA_ID, binding),
            "validation_fact_digest": validation.digest,
        },
        maximum_bytes=8192,
    )
