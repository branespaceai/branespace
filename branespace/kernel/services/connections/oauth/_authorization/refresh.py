"""Same-generation maintenance authority and one-use refresh commitments."""

from dataclasses import dataclass

from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest

from .._discovery.metadata_effects import (
    INVOCATION_FIELDS,
    INVOCATION_SCHEMA_ID,
    SEAL_EXCLUDED,
    validate_effect_identity,
)
from .._operation_records.operations import positive_integer
from .._protocol.effects import (
    OAUTH_STEWARD_PLUGIN_ID,
    OAUTH_TOKEN_REFRESH,
    OAuthTokenRefreshRequest,
)
from .._protocol.values import bounded_value, digest, record, value_digest
from .ceremony_approvals import OAuthCeremonyApproval
from .credentials import (
    _PARENTS,
    BINDING_SCHEMA_ID,
    POINTER_SCHEMA_ID,
    OAuthCredentialBundleMetadata,
)

MAINTENANCE_SCOPE_SCHEMA_ID = "connection.authorization.oauth.refresh_maintenance.scope.v1"
REFRESH_SEAL_SCHEMA_ID = "connection.authorization.oauth.refresh.operation_seal.v1"
REFRESH_INTENT_SCHEMA_ID = "connection.authorization.oauth.refresh_intent.v1"
REFRESH_VALIDATION_SCHEMA_ID = "connection.authorization.oauth.refresh_candidate.validation.v1"
REFRESH_INVOCATION_FIELDS = (INVOCATION_FIELDS - {"initiator"}) | {
    "caller_plugin_id",
    "credential_revision",
    "credential_pointer_digest",
    "grant_event_revision",
}


def maintenance_scope(*, binding, approval):
    if (
        type(approval) is not OAuthCeremonyApproval
        or approval.payload["state"] != "consumed"
        or approval.payload["parents"]["allow_refresh"] is not True
        or binding["ceremony_approval_digest"] != approval.digest
    ):
        raise ValueError("oauth_refresh_authority_invalid")
    p = approval.payload["parents"]
    return bounded_value(
        {
            "authorization_id": binding["authorization_id"],
            "generation": binding["generation"],
            "authorization_binding_digest": value_digest(BINDING_SCHEMA_ID, binding),
            "connection_id": binding["connection_id"],
            "authorization_profile_id": binding["authorization_profile_id"],
            "granted_scopes": binding["granted_scopes"],
            "ceremony_approval_digest": approval.digest,
            **binding["parent_bindings"],
            "registration_issuer_digest": p["registration_issuer_digest"],
            "protected_resource_digest": p["protected_resource_digest"],
            "token_endpoint_digest": value_digest(
                "connection.authorization.oauth.endpoint.v1",
                p["network_binding"]["endpoints"]["token_endpoint"],
            ),
            "token_policy_digest": p["network_binding"]["token_policy_digest"],
        },
        maximum_bytes=16384,
    )


def refresh_grant_key(scope):
    return {
        "caller_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
        "capability_name": OAUTH_TOKEN_REFRESH.capability_name,
        "risk_class": OAUTH_TOKEN_REFRESH.risk_class,
        "authority_scope_schema_id": MAINTENANCE_SCOPE_SCHEMA_ID,
        "authority_scope_digest": scoped_authority_scope_digest(scope),
    }


def refresh_intent(*, scope, pointer, grant_event_revision):
    positive_integer(grant_event_revision)
    return value_digest(
        REFRESH_INTENT_SCHEMA_ID,
        {
            "authority_scope": scope,
            "credential_pointer_digest": value_digest(POINTER_SCHEMA_ID, pointer),
            "credential_revision": pointer["bundle_revision"],
            "grant_event_revision": grant_event_revision,
        },
    )


def refresh_operation_seal(value):
    return value_digest(
        REFRESH_SEAL_SCHEMA_ID, {k: value[k] for k in REFRESH_INVOCATION_FIELDS - SEAL_EXCLUDED}
    )


@dataclass(frozen=True, slots=True, repr=False)
class OAuthRefreshEffect:
    payload: object

    def __post_init__(self):
        v = validate_effect_identity(
            self.payload,
            package=OAUTH_TOKEN_REFRESH,
            scope_schema_id=MAINTENANCE_SCOPE_SCHEMA_ID,
            seal_schema_id=REFRESH_SEAL_SCHEMA_ID,
            fields=REFRESH_INVOCATION_FIELDS,
        )
        positive_integer(v["credential_revision"])
        positive_integer(v["grant_event_revision"])
        digest(v["credential_pointer_digest"])
        if (
            v["caller_plugin_id"] != OAUTH_STEWARD_PLUGIN_ID
            or v["authority_scope_digest"] != scoped_authority_scope_digest(v["authority_scope"])
            or v["operation_seal_digest"] != refresh_operation_seal(v)
        ):
            raise ValueError("oauth_refresh_effect_invalid")
        object.__setattr__(self, "payload", bounded_value(v, maximum_bytes=16384))
        _ = self.request

    @property
    def kind(self):
        return "refresh"

    @property
    def digest(self):
        return value_digest(INVOCATION_SCHEMA_ID, self.payload)

    @property
    def request(self):
        return OAuthTokenRefreshRequest(
            {
                "schema_version": 1,
                "effect_kind": "refresh",
                **{
                    k: self.payload[k]
                    for k in (
                        "operation_id",
                        "authority_scope_digest",
                        "operation_seal_digest",
                        "deadline_epoch_ms",
                        "nonce",
                    )
                },
            }
        )

    def require_parents(self, *, operation, approval, binding, pointer):
        v, o = self.payload, operation.record.payload
        expected_scope = maintenance_scope(binding=binding, approval=approval)
        if (
            operation.state.kind != "refresh"
            or operation.state.stage != "refreshing"
            or any(v[k] != o[k] for k in ("operation_id", "authorization_id", "lease_generation"))
            or v["operation_revision"] != operation.state.revision
            or v["authority_scope"] != expected_scope
            or v["credential_revision"] != pointer["bundle_revision"]
            or v["credential_pointer_digest"] != value_digest(POINTER_SCHEMA_ID, pointer)
            or pointer["binding_digest"] != expected_scope["authorization_binding_digest"]
            or v["deadline_epoch_ms"] > o["deadline_epoch_ms"]
            or o["request_commitment_digest"]
            != refresh_intent(
                scope=expected_scope,
                pointer=pointer,
                grant_event_revision=v["grant_event_revision"],
            )
        ):
            raise ValueError("oauth_refresh_effect_invalid")


def require_refresh_candidate(candidate, *, operation, approval, effect, custody, binding, pointer):
    effect.record.require_parents(
        operation=operation, approval=approval, binding=binding, pointer=pointer
    )
    v, o, c = candidate.payload, operation.record.payload, custody.record
    if (
        custody.record["bundle_kind"] != "credential"
        or any(
            v[k] != c[k]
            for k in ("authorization_id", "operation_id", "generation", "bundle_revision")
        )
        or v["generation"] != binding["generation"]
        or v["bundle_revision"] != o["lease_generation"]
        or v["bundle_revision"] <= pointer["bundle_revision"]
        or v["resource_indicator_digest"] != binding["parent_bindings"]["resource_indicator_digest"]
        or not o["deadline_epoch_ms"] - 30000
        <= v["issued_at_epoch_ms"]
        < effect.record.payload["deadline_epoch_ms"]
    ):
        raise ValueError("oauth_refresh_candidate_invalid")


@dataclass(frozen=True, slots=True, repr=False)
class OAuthRefreshValidation:
    payload: object

    def __post_init__(self):
        payload = bounded_value(self.payload, maximum_bytes=32768)
        v = record(
            payload,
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
                "prior_pointer_digest",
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
                "grant_event_revision",
                "authorization_binding_digest",
            },
        )
        candidate = OAuthCredentialBundleMetadata(v["candidate_metadata"])
        if (
            v["schema_id"] != REFRESH_VALIDATION_SCHEMA_ID
            or type(v["schema_version"]) is not int
            or v["schema_version"] != 1
            or v["candidate_metadata_digest"] != candidate.digest
            or any(
                v[k] != candidate.payload[k] or type(v[k]) is not type(candidate.payload[k])
                for k in ("authorization_id", "operation_id", "generation", "bundle_revision")
            )
        ):
            raise ValueError("oauth_refresh_validation_invalid")
        for k, item in v.items():
            if k.endswith("_digest"):
                digest(item)
        for item in record(v["parent_bindings"], set(_PARENTS)).values():
            digest(item)
        for k in (
            "expected_authorization_revision",
            "expected_credential_revision",
            "lease_generation",
            "credential_mutation_fence_revision",
            "observed_at_epoch_ms",
            "grant_event_revision",
        ):
            positive_integer(v[k])
        if v["currentness_observation_digest"] != value_digest(
            REFRESH_VALIDATION_SCHEMA_ID + ".currentness",
            {k: item for k, item in v.items() if k != "currentness_observation_digest"},
        ):
            raise ValueError("oauth_refresh_validation_invalid")
        object.__setattr__(self, "payload", payload)

    @property
    def digest(self):
        return value_digest(REFRESH_VALIDATION_SCHEMA_ID, self.payload)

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
        credential_revision,
        binding,
        pointer,
    ):
        require_refresh_candidate(
            candidate,
            operation=operation,
            approval=approval,
            effect=effect,
            custody=custody,
            binding=binding,
            pointer=pointer,
        )
        c, o, e = candidate.payload, operation.record.payload, effect.record.payload
        if (
            effect.state.stage != "traced"
            or effect.trace["terminal_state"] != "succeeded"
            or custody.state.status != "written"
            or tuple(c["granted_scopes"]) != tuple(binding["granted_scopes"])
            or not c["issued_at_epoch_ms"]
            <= observed_at_epoch_ms
            < min(c["expires_at_epoch_ms"], e["deadline_epoch_ms"])
            or authorization_revision != o["expected_authorization_revision"] + 1
            or credential_revision != pointer["bundle_revision"]
        ):
            raise ValueError("oauth_refresh_validation_invalid")
        v = {
            "schema_id": REFRESH_VALIDATION_SCHEMA_ID,
            "schema_version": 1,
            **{
                k: c[k]
                for k in ("authorization_id", "operation_id", "generation", "bundle_revision")
            },
            "candidate_metadata": c,
            "candidate_metadata_digest": candidate.digest,
            "operation_record_digest": operation.record.digest,
            "approval_record_digest": approval.digest,
            "prior_pointer_digest": value_digest(POINTER_SCHEMA_ID, pointer),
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
            "parent_bindings": binding["parent_bindings"],
            "observed_at_epoch_ms": observed_at_epoch_ms,
            "grant_event_revision": e["grant_event_revision"],
            "authorization_binding_digest": value_digest(BINDING_SCHEMA_ID, binding),
        }
        v["currentness_observation_digest"] = value_digest(
            REFRESH_VALIDATION_SCHEMA_ID + ".currentness", v
        )
        return cls(v)

    def require_parents(self, **parents):
        expected = self.from_parents(
            candidate=OAuthCredentialBundleMetadata(self.payload["candidate_metadata"]),
            observed_at_epoch_ms=self.payload["observed_at_epoch_ms"],
            **parents,
        )
        if self != expected:
            raise ValueError("oauth_refresh_validation_invalid")
