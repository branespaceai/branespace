"""Complete normalized issuer evidence; historical commitments confer no authority."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

from .._operation_records.events import OAuthOperationSnapshot
from .._protocol.endpoints import canonical_oauth_issuer
from .._protocol.registration import OAuthClientRegistration
from .._protocol.resource_bindings import (
    INDICATOR_SCHEMA_ID,
    OAuthResourceIndicator,
    oauth_protected_resource_digest,
    oauth_registration_issuer_digest,
)
from .._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    value_digest,
)
from .approvals import OAuthMetadataDiscoveryApproval
from .metadata import (
    OAuthPublicMetadataDocument,
    metadata_discovery_origin,
    oauth_metadata_candidate_uri,
)
from .metadata_effects import OAuthMetadataEffect, metadata_source_digest

CANDIDATES_SCHEMA_ID = "connection.authorization.oauth.authorization_server_candidates.v1"
ADAPTER_CURRENTNESS_SCHEMA_ID = "connection.authorization.oauth.adapter_currentness.v1"
ISSUER_SELECTION_SCHEMA_ID = "connection.authorization.oauth.issuer_selection.v1"
ISSUER_SELECTION_MAX_BYTES = 163840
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
_PROOF_PARENT_FIELDS = frozenset(
    (
        "operation_id",
        "authorization_id",
        "lease_generation",
        "protected_resource",
        "protected_resource_digest",
        "registration_issuer_digest",
        "protected_resource_metadata_digest",
        "authorization_profile_id",
        "authorization_profile_digest",
        "registration_selection_digest",
        "registration_record_digest",
        "adapter_selection_digest",
        "adapter_currentness_digest",
        "network_policy_id",
        "network_policy_digest",
        "discovery_rules_id",
        "resource_indicator_digest",
        "resource_endpoint_binding_digest",
    )
)
ISSUER_SELECTION_FIELDS = _PROOF_PARENT_FIELDS | {
    "schema_id",
    "schema_version",
    "proof_revision",
    "issuer",
    "authorization_server_candidates_digest",
    "authorization_server_metadata_record",
    "authorization_server_metadata_digest",
    "authorization_server_metadata_uri",
    "audience_mechanism",
    "issuer_response_validation",
    "metadata_effect_id",
    "metadata_invocation_digest",
    "metadata_request_digest",
    "metadata_trace_digest",
    "metadata_result_commitment_digest",
    "issued_at_epoch_ms",
    "expires_at_epoch_ms",
}


def _invalid():
    raise OAuthContractValidationError("oauth_issuer_candidates_invalid")


def _invalid_proof():
    raise OAuthContractValidationError("oauth_issuer_selection_invalid")


def _indicator_digest(v):
    return OAuthResourceIndicator(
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
    ).digest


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
            "source_uri": metadata_discovery_origin(document),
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
            or metadata_discovery_origin(document)
            != oauth_metadata_candidate_uri(
                v["protected_resource"], metadata_role="protected_resource"
            )
            or v["protected_resource_metadata_digest"] != document.digest
            or v["metadata_result_commitment_digest"]
            != metadata_document_result_digest(v["metadata_request_digest"], document)
        ):
            _invalid()
        if _indicator_digest(v) != v["resource_indicator_digest"]:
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
            != metadata_source_digest("protected_resource", metadata_discovery_origin(document))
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
            or metadata_discovery_origin(document)
            != oauth_metadata_candidate_uri(r["issuer"], metadata_role="authorization_server")
        ):
            _invalid()
        public = d["public_document"]
        if (
            public["issuer"] != r["issuer"]
            or "code" not in public["response_types_supported"]
            or "S256" not in public.get("code_challenge_methods_supported", ())
            or "authorization_code"
            not in public.get("grant_types_supported", ("authorization_code", "implicit"))
            or r["token_endpoint_auth_method"]
            not in public.get("token_endpoint_auth_methods_supported", ("client_secret_basic",))
        ):
            _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class OAuthIssuerSelectionProof:
    """Validated ceremony evidence, never consent, freshness renewal or a use grant."""

    payload: object

    def __post_init__(self):
        v = record(
            bounded_value(self.payload, maximum_bytes=ISSUER_SELECTION_MAX_BYTES),
            ISSUER_SELECTION_FIELDS,
        )
        if (
            v["schema_id"] != ISSUER_SELECTION_SCHEMA_ID
            or type(v["schema_version"]) is not int
            or v["schema_version"] != 1
            or type(v["proof_revision"]) is not int
            or v["proof_revision"] != 1
            or v["network_policy_id"] != "oauth_public_strict.v1"
            or v["discovery_rules_id"] != "connection.authorization.oauth.standard_discovery.v1"
            or v["audience_mechanism"] != "rfc8707_single_resource"
            or v["issuer_response_validation"] != "rfc9207_required"
        ):
            _invalid_proof()
        for k in ("operation_id", "authorization_id", "metadata_effect_id"):
            identity(v[k])
        for k in ("lease_generation", "issued_at_epoch_ms", "expires_at_epoch_ms"):
            if type(v[k]) is not int or not 1 <= v[k] < 2**63:
                _invalid_proof()
        for k in ISSUER_SELECTION_FIELDS:
            if k.endswith("_digest"):
                digest(v[k])
        document = OAuthPublicMetadataDocument(v["authorization_server_metadata_record"])
        d = document.payload
        if d["metadata_role"] != "authorization_server":
            _invalid_proof()
        if (
            not 0 < v["expires_at_epoch_ms"] - v["issued_at_epoch_ms"] <= 120000
            or _indicator_digest(v) != v["resource_indicator_digest"]
            or v["registration_issuer_digest"] != oauth_registration_issuer_digest(v["issuer"])
            or d["public_document"]["issuer"] != v["issuer"]
            or v["authorization_server_metadata_uri"] != d["source_uri"]
            or metadata_discovery_origin(document)
            != oauth_metadata_candidate_uri(v["issuer"], metadata_role="authorization_server")
            or v["authorization_server_metadata_digest"] != document.digest
            or v["metadata_result_commitment_digest"]
            != metadata_document_result_digest(v["metadata_request_digest"], document)
        ):
            _invalid_proof()
        object.__setattr__(
            self, "payload", bounded_value(v, maximum_bytes=ISSUER_SELECTION_MAX_BYTES)
        )

    @property
    def digest(self):
        return value_digest(ISSUER_SELECTION_SCHEMA_ID, self.payload)

    @classmethod
    def from_parents(
        cls,
        *,
        operation,
        approval,
        registration,
        candidates,
        server_effect,
        trace,
        document,
        issued_at_epoch_ms,
    ):
        if (
            type(operation) is not OAuthOperationSnapshot
            or type(approval) is not OAuthMetadataDiscoveryApproval
            or type(candidates) is not OAuthAuthorizationServerCandidates
            or type(server_effect) is not OAuthMetadataEffect
            or not isinstance(trace, Mapping)
            or type(issued_at_epoch_ms) is not int
            or not 1 <= issued_at_epoch_ms < 2**63
        ):
            _invalid_proof()
        server_effect.require_parents(operation, approval)
        if (
            not approval.payload["issued_at_epoch_ms"]
            <= issued_at_epoch_ms
            < server_effect.payload["deadline_epoch_ms"]
        ):
            _invalid_proof()
        candidates.require_invocation(server_effect)
        candidates.require_server_document(registration=registration, document=document)
        if (
            trace.get("terminal_state") != "succeeded"
            or trace.get("invocation_digest") != server_effect.digest
            or trace.get("dispatch_classification") != "possibly_dispatched"
            or trace.get("private_result_commitment_digest")
            != metadata_document_result_digest(server_effect.request.digest, document)
        ):
            _invalid_proof()
        # The writer/replay participant supplies the validated canonical second
        # trace, whose invocation already binds the canonical first-read candidates.
        return cls(
            {
                "schema_id": ISSUER_SELECTION_SCHEMA_ID,
                "schema_version": 1,
                "proof_revision": 1,
                **{k: candidates.payload[k] for k in _PROOF_PARENT_FIELDS},
                "issuer": candidates.payload["registered_issuer"],
                "authorization_server_candidates_digest": candidates.digest,
                "authorization_server_metadata_record": document.payload,
                "authorization_server_metadata_digest": document.digest,
                "authorization_server_metadata_uri": document.payload["source_uri"],
                "audience_mechanism": "rfc8707_single_resource",
                "issuer_response_validation": "rfc9207_required",
                "metadata_effect_id": server_effect.payload["effect_id"],
                "metadata_invocation_digest": server_effect.digest,
                "metadata_request_digest": server_effect.request.digest,
                "metadata_trace_digest": value_digest(
                    "connection.authorization.oauth.effect_trace.v1", trace
                ),
                "metadata_result_commitment_digest": trace["private_result_commitment_digest"],
                "issued_at_epoch_ms": issued_at_epoch_ms,
                "expires_at_epoch_ms": min(
                    operation.record.payload["deadline_epoch_ms"], issued_at_epoch_ms + 120000
                ),
            }
        )

    def require_parents(
        self, *, operation, approval, registration, candidates, server_effect, trace
    ):
        if self != self.from_parents(
            operation=operation,
            approval=approval,
            registration=registration,
            candidates=candidates,
            server_effect=server_effect,
            trace=trace,
            document=OAuthPublicMetadataDocument(
                self.payload["authorization_server_metadata_record"]
            ),
            issued_at_epoch_ms=self.payload["issued_at_epoch_ms"],
        ):
            _invalid_proof()

    def require_admission_window(self, *, epoch_ms):
        """A pure time predicate. The host must also enforce its original monotonic cutoff."""
        if (
            type(epoch_ms) is not int
            or not self.payload["issued_at_epoch_ms"]
            <= epoch_ms
            < self.payload["expires_at_epoch_ms"]
        ):
            _invalid_proof()
