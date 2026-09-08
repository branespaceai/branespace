"""Complete normalized issuer evidence; historical commitments confer no authority."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

from ._approvals import OAuthMetadataDiscoveryApproval
from ._endpoints import canonical_oauth_issuer
from ._metadata import OAuthPublicMetadataDocument, oauth_metadata_candidate_uri
from ._metadata_effects import OAuthMetadataEffect, metadata_source_digest
from ._operation_events import OAuthOperationSnapshot
from ._registration import OAuthClientRegistration
from ._resource_bindings import (
    INDICATOR_SCHEMA_ID,
    OAuthResourceIndicator,
    oauth_protected_resource_digest,
    oauth_registration_issuer_digest,
)
from ._values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    value_digest,
)

CANDIDATES_SCHEMA_ID = "connection.authorization.oauth.authorization_server_candidates.v1"
ADAPTER_CURRENTNESS_SCHEMA_ID = "connection.authorization.oauth.adapter_currentness.v1"
CANDIDATES_MAX_BYTES = 196608
CANDIDATES_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "observation_revision",
        "operation_id",
        "authorization_id",
        "lease_generation",
        "discovery_approval_digest",
        "authorization_profile_id",
        "authorization_profile_digest",
        "registration_selection_digest",
        "registration_record_digest",
        "adapter_selection_digest",
        "adapter_currentness_digest",
        "network_policy_id",
        "network_policy_digest",
        "discovery_rules_id",
        "protected_resource",
        "protected_resource_digest",
        "registered_issuer",
        "registration_issuer_digest",
        "authorization_servers",
        "protected_resource_metadata_record",
        "protected_resource_metadata_digest",
        "metadata_effect_id",
        "metadata_invocation_digest",
        "metadata_request_digest",
        "metadata_trace_digest",
        "metadata_result_commitment_digest",
        "resource_indicator_digest",
        "resource_endpoint_binding_digest",
    )
)
_REVIEW_FIELDS = frozenset(
    (
        "authorization_profile_id",
        "authorization_profile_digest",
        "registration_selection_digest",
        "registration_record_digest",
        "adapter_selection_digest",
        "network_policy_id",
        "network_policy_digest",
        "discovery_rules_id",
        "protected_resource_digest",
        "registration_issuer_digest",
        "resource_indicator_digest",
        "resource_endpoint_binding_digest",
    )
)


def _invalid():
    raise OAuthContractValidationError("oauth_issuer_candidates_invalid")


def adapter_currentness_digest(choice):
    """Exact selected runtime provenance, never a substitute for live activation joins."""
    return value_digest(
        ADAPTER_CURRENTNESS_SCHEMA_ID,
        {
            "schema_version": 1,
            **{
                k: choice[k]
                for k in (
                    "descriptor_digest",
                    "activated_manifest_digest",
                    "runtime_artifact_revision",
                )
            },
        },
    )


def metadata_document_result_digest(request_digest, document):
    if type(document) is not OAuthPublicMetadataDocument:
        _invalid()
    digest(request_digest)
    return value_digest(
        "connection.authorization.oauth.effect_result_sink.v1",
        {
            "request_digest": request_digest,
            "metadata_role": document.payload["metadata_role"],
            "source_uri": document.payload["source_uri"],
            "outcome": "found",
            "document_digest": document.digest,
        },
    )


def require_resource_header_method(document):
    if (
        type(document) is not OAuthPublicMetadataDocument
        or document.payload["metadata_role"] != "protected_resource"
    ):
        _invalid()
    public = document.payload["public_document"]
    if "bearer_methods_supported" in public and "header" not in public["bearer_methods_supported"]:
        _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class OAuthAuthorizationServerCandidates:
    payload: object

    def __post_init__(self):
        v = record(
            bounded_value(self.payload, maximum_bytes=CANDIDATES_MAX_BYTES), CANDIDATES_FIELDS
        )
        if (
            v["schema_id"] != CANDIDATES_SCHEMA_ID
            or type(v["schema_version"]) is not int
            or v["schema_version"] != 1
            or type(v["observation_revision"]) is not int
            or v["observation_revision"] != 1
            or type(v["lease_generation"]) is not int
            or not 1 <= v["lease_generation"] < 2**63
            or v["network_policy_id"] != "oauth_public_strict.v1"
            or v["discovery_rules_id"] != "connection.authorization.oauth.standard_discovery.v1"
        ):
            _invalid()
        for field in ("operation_id", "authorization_id", "metadata_effect_id"):
            identity(v[field])
        for field in CANDIDATES_FIELDS:
            if field.endswith("_digest"):
                digest(v[field])
        document = OAuthPublicMetadataDocument(v["protected_resource_metadata_record"])
        require_resource_header_method(document)
        d = document.payload
        if d["metadata_role"] != "protected_resource":
            _invalid()
        canonical = tuple(
            sorted(canonical_oauth_issuer(s) for s in d["public_document"]["authorization_servers"])
        )
        if (
            canonical_oauth_issuer(v["registered_issuer"]) != v["registered_issuer"]
            or not isinstance(v["authorization_servers"], FrozenJsonArray)
            or tuple(v["authorization_servers"]) != canonical
            or canonical.count(v["registered_issuer"]) != 1
            or v["protected_resource"] != d["public_document"]["resource"]
            or v["protected_resource_digest"]
            != oauth_protected_resource_digest(v["protected_resource"])
            or v["registration_issuer_digest"]
            != oauth_registration_issuer_digest(v["registered_issuer"])
            or d["source_uri"]
            != oauth_metadata_candidate_uri(
                v["protected_resource"], metadata_role="protected_resource"
            )
            or v["protected_resource_metadata_digest"] != document.digest
            or v["metadata_result_commitment_digest"]
            != metadata_document_result_digest(v["metadata_request_digest"], document)
        ):
            _invalid()
        indicator = OAuthResourceIndicator(
            {
                "schema_id": INDICATOR_SCHEMA_ID,
                "schema_version": 1,
                "audience_mechanism": "rfc8707_single_resource",
                **{
                    k: v[k]
                    for k in (
                        "authorization_profile_id",
                        "authorization_profile_digest",
                        "registration_selection_digest",
                        "registration_record_digest",
                        "protected_resource",
                        "protected_resource_digest",
                    )
                },
            }
        )
        if indicator.digest != v["resource_indicator_digest"]:
            _invalid()
        object.__setattr__(self, "payload", bounded_value(v, maximum_bytes=CANDIDATES_MAX_BYTES))

    @property
    def digest(self):
        return value_digest(CANDIDATES_SCHEMA_ID, self.payload)

    @classmethod
    def from_parents(cls, *, operation, approval, first_effect, trace, document, registered_issuer):
        if (
            type(operation) is not OAuthOperationSnapshot
            or type(approval) is not OAuthMetadataDiscoveryApproval
            or type(first_effect) is not OAuthMetadataEffect
            or type(document) is not OAuthPublicMetadataDocument
        ):
            _invalid()
        first_effect.require_parents(operation, approval)
        e, p = first_effect.payload, approval.payload["parents"]
        if (
            e["authority_scope"]["metadata_role"] != "protected_resource"
            or trace["terminal_state"] != "succeeded"
            or trace["invocation_digest"] != first_effect.digest
            or trace["dispatch_classification"] != "possibly_dispatched"
            or e["authority_scope"]["source_uri_digest"]
            != metadata_source_digest("protected_resource", document.payload["source_uri"])
        ):
            _invalid()
        # The canonical journal independently validates the full prior trace;
        # this pure join also checks its exact commitment to the normalized document.
        return cls(
            {
                "schema_id": CANDIDATES_SCHEMA_ID,
                "schema_version": 1,
                "observation_revision": 1,
                **{k: e[k] for k in ("operation_id", "authorization_id", "lease_generation")},
                **{k: p[k] for k in _REVIEW_FIELDS},
                "discovery_approval_digest": approval.digest,
                "adapter_currentness_digest": adapter_currentness_digest(p["adapter_choice"]),
                "protected_resource": document.payload["public_document"]["resource"],
                "registered_issuer": registered_issuer,
                "authorization_servers": sorted(
                    canonical_oauth_issuer(s)
                    for s in document.payload["public_document"]["authorization_servers"]
                ),
                "protected_resource_metadata_record": document.payload,
                "protected_resource_metadata_digest": document.digest,
                "metadata_effect_id": e["effect_id"],
                "metadata_invocation_digest": first_effect.digest,
                "metadata_request_digest": first_effect.request.digest,
                "metadata_trace_digest": value_digest(
                    "connection.authorization.oauth.effect_trace.v1", trace
                ),
                "metadata_result_commitment_digest": trace["private_result_commitment_digest"],
            }
        )

    def require_parents(self, *, operation, approval, first_effect, trace):
        if self != self.from_parents(
            operation=operation,
            approval=approval,
            first_effect=first_effect,
            trace=trace,
            document=OAuthPublicMetadataDocument(
                self.payload["protected_resource_metadata_record"]
            ),
            registered_issuer=self.payload["registered_issuer"],
        ):
            _invalid()

    def require_invocation(self, invocation):
        if type(invocation) is not OAuthMetadataEffect:
            _invalid()
        s, v = invocation.payload["authority_scope"], self.payload
        if (
            s["metadata_role"] != "authorization_server"
            or any(
                s[k] != v[k]
                for k in (
                    "operation_id",
                    "authorization_id",
                    "lease_generation",
                    "protected_resource_metadata_digest",
                    "registration_issuer_digest",
                    "network_policy_id",
                    "network_policy_digest",
                    "discovery_rules_id",
                )
            )
            or s["approval_record_digest"] != v["discovery_approval_digest"]
            or s["authorization_server_candidates_digest"] != self.digest
            or s["source_uri_digest"]
            != metadata_source_digest(
                "authorization_server",
                oauth_metadata_candidate_uri(
                    v["registered_issuer"], metadata_role="authorization_server"
                ),
            )
        ):
            _invalid()

    def require_server_document(self, *, registration, document):
        """The fixed profile and RFC metadata defaults, without scope selection or effects."""
        if (
            type(registration) is not OAuthClientRegistration
            or type(document) is not OAuthPublicMetadataDocument
        ):
            _invalid()
        r, d, v = registration.payload, document.payload, self.payload
        if (
            registration.digest != v["registration_record_digest"]
            or any(
                r[k] != v[k]
                for k in (
                    "authorization_profile_id",
                    "authorization_profile_digest",
                    "protected_resource",
                )
            )
            or r["issuer"] != v["registered_issuer"]
            or d["metadata_role"] != "authorization_server"
            or d["source_uri"]
            != oauth_metadata_candidate_uri(r["issuer"], metadata_role="authorization_server")
        ):
            _invalid()
        public = d["public_document"]
        if (
            public["issuer"] != r["issuer"]
            or public.get("authorization_response_iss_parameter_supported") is not True
            or "code" not in public["response_types_supported"]
            or "S256" not in public.get("code_challenge_methods_supported", ())
            or "authorization_code"
            not in public.get("grant_types_supported", ("authorization_code", "implicit"))
            or r["token_endpoint_auth_method"]
            not in public.get("token_endpoint_auth_methods_supported", ("client_secret_basic",))
        ):
            _invalid()
