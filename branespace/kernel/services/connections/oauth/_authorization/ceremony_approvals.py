"""Second-phase consent and its deterministic, public endpoint binding.

The canonical journal supplies the actual discovery parents. Decoding a review
or constructing its endpoint projection never grants an effect.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from branespace.kernel.domain.external_authorizations.approvals import ExternalApprovalState
from branespace.kernel.domain.governance.credential_response_policy import (
    BEARER_RESPONSE_GUARD_DIGEST,
)
from branespace.kernel.domain.substrate.json_values import owned_json_unchanged, owned_json_witness

from .._discovery.approvals import (
    APPROVAL_FIELDS,
    DISCOVERY_PARENT_FIELDS,
    OAuthMetadataDiscoveryApproval,
    _parents,
    transition_approval,
    validate_approval_header,
)
from .._discovery.issuer_candidates import OAuthIssuerSelectionProof
from .._discovery.metadata import OAuthPublicMetadataDocument, oauth_metadata_candidate_uri
from .._protocol.registration import OAuthClientRegistration, _scopes
from .._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    record,
    value_digest,
)

CEREMONY_APPROVAL_SCHEMA_ID = "connection.authorization.oauth.ceremony_approval.v1"
NETWORK_BINDING_SCHEMA_ID = "connection.authorization.oauth.network_binding.v1"
CEREMONY_MAX_BYTES = 262144
_CEREMONY_ENCODER = value_digest
REGISTRATION_SCOPE_POLICY = "registration_choice_v1"
CEREMONY_PARENT_FIELDS = DISCOVERY_PARENT_FIELDS | {
    "discovery_approval_digest",
    "registration_record",
    "issuer_selection_record",
    "issuer_selection_digest",
    "network_binding",
    "network_binding_digest",
    "requested_scopes",
    "allow_refresh",
    "bearer_response_guard_digest",
}


def _invalid():
    raise OAuthContractValidationError("oauth_ceremony_approval_invalid")


def ceremony_requested_scopes(
    *,
    registration,
    proof,
    resource,
    allow_refresh,
    previous_scopes=(),
    scope_request_policy=REGISTRATION_SCOPE_POLICY,
):
    """Preserve provider choice; named requests retain current and previous requirements."""
    if scope_request_policy not in (None, REGISTRATION_SCOPE_POLICY):
        _invalid()
    scopes = set(registration.payload["default_scopes"])
    if type(previous_scopes) is tuple:
        previous_scopes = list(previous_scopes)
    scopes.update(_scopes(bounded_value({"scopes": previous_scopes})["scopes"]))
    provider_choice = not scopes and scope_request_policy == REGISTRATION_SCOPE_POLICY
    if resource is not None:
        document = OAuthPublicMetadataDocument(resource)
        if document.digest != proof.payload["protected_resource_metadata_digest"]:
            _invalid()
        if provider_choice:
            return []
        challenge = document.payload.get("discovery", {}).get("challenge") or {}
        scopes.update(
            challenge.get("scopes", document.payload["public_document"].get("scopes_supported", ()))
        )
    if provider_choice:
        return []
    server = proof.payload["authorization_server_metadata_record"]["public_document"]
    if allow_refresh and "offline_access" in server.get("scopes_supported", ()):
        scopes.add("offline_access")
    result = sorted(scopes)
    _scopes(bounded_value({"scopes": result})["scopes"])
    return result


def ceremony_allows_granted_scopes(*, approval, granted_scopes):
    """An unnamed request delegates scope choice to the reviewed provider ceremony.

    Named requests remain a ceiling. The resulting generation and every refresh
    are pinned to the exact returned set, never to this initial selection rule.
    """
    requested = approval.payload["parents"]["requested_scopes"]
    return not requested or set(granted_scopes) <= set(requested)


def network_binding(*, proof, registration, resource_source_digest, token_policy_digest):
    """All endpoints derive from the reviewed registration and exact discovery evidence."""
    if (
        type(proof) is not OAuthIssuerSelectionProof
        or type(registration) is not OAuthClientRegistration
    ):
        _invalid()
    digest(resource_source_digest)
    digest(token_policy_digest)
    p, r = proof.payload, registration.payload
    if registration.digest != p["registration_record_digest"]:
        _invalid()
    document = p["authorization_server_metadata_record"]
    urls = {
        "protected_resource": p["protected_resource"],
        "protected_resource_metadata": oauth_metadata_candidate_uri(
            p["protected_resource"], metadata_role="protected_resource"
        ),
        "authorization_server_metadata": document["source_uri"],
        "authorization_endpoint": document["public_document"]["authorization_endpoint"],
        "token_endpoint": document["public_document"]["token_endpoint"],
        "callback": r["callback_uri"],
    }
    endpoints = {}
    for role, uri in urls.items():
        parsed = urlsplit(uri)
        endpoints[role] = {
            "uri": uri,
            "scheme": parsed.scheme,
            "origin": parsed.scheme + "://" + parsed.netloc,
            "host": parsed.hostname,
            "port": parsed.port or 443,
            "path": parsed.path,
        }
    return bounded_value(
        {
            "schema_id": NETWORK_BINDING_SCHEMA_ID,
            "schema_version": 1,
            **{
                k: p[k]
                for k in (
                    "operation_id",
                    "authorization_id",
                    "lease_generation",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                    "protected_resource",
                    "protected_resource_digest",
                    "issuer",
                    "authorization_server_candidates_digest",
                    "protected_resource_metadata_digest",
                    "authorization_server_metadata_digest",
                    "registration_selection_digest",
                    "registration_record_digest",
                    "adapter_selection_digest",
                    "adapter_currentness_digest",
                    "resource_indicator_digest",
                    "resource_endpoint_binding_digest",
                    "audience_mechanism",
                    "issuer_response_validation",
                    "network_policy_id",
                )
            },
            "issuer_selection_digest": proof.digest,
            "protected_resource_source_digest": resource_source_digest,
            "authorization_server_source_digest": document["source_document_digest"],
            "metadata_policy_digest": p["network_policy_digest"],
            "token_policy_digest": token_policy_digest,
            "endpoints": endpoints,
            "redirect_policy": "host_requests_no_redirects",
            "tls_policy": "native_ca_exact_hostname_tls12_minimum",
            "data_egress_class": "oauth_control_plane",
        },
        maximum_bytes=32768,
    )


@dataclass(frozen=True, slots=True, repr=False)
class OAuthCeremonyApproval:
    payload: object
    _digest_witness: object = field(default=None, init=False, repr=False, compare=False)
    _digest_value: str | None = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self):
        payload = bounded_value(self.payload, maximum_bytes=CEREMONY_MAX_BYTES)
        v = record(payload, APPROVAL_FIELDS)
        validate_approval_header(v, schema_id=CEREMONY_APPROVAL_SCHEMA_ID, phase="browser_ceremony")
        scope_fields = {"protected_resource_metadata_record", "previously_granted_scopes"}
        recorded_scope_fields = scope_fields & v["parents"].keys()
        if recorded_scope_fields and recorded_scope_fields != scope_fields:
            _invalid()
        policy_fields = {"scope_request_policy"} & v["parents"].keys()
        if policy_fields and (
            not recorded_scope_fields
            or v["parents"]["scope_request_policy"] != REGISTRATION_SCOPE_POLICY
        ):
            _invalid()
        p = record(v["parents"], CEREMONY_PARENT_FIELDS | recorded_scope_fields | policy_fields)
        _parents({k: p[k] for k in DISCOVERY_PARENT_FIELDS})
        for k in CEREMONY_PARENT_FIELDS:
            if k.endswith("_digest"):
                digest(p[k])
        registration = OAuthClientRegistration(p["registration_record"])
        proof = OAuthIssuerSelectionProof(p["issuer_selection_record"])
        n = p["network_binding"]
        if (
            not isinstance(n, Mapping)
            or not {"protected_resource_source_digest", "token_policy_digest"} <= n.keys()
        ):
            _invalid()
        if (
            registration.digest != p["registration_record_digest"]
            or proof.digest != p["issuer_selection_digest"]
            or any(proof.payload[k] != v[k] for k in ("operation_id", "authorization_id"))
            or any(
                proof.payload[k] != p[k]
                for k in (
                    "authorization_profile_id",
                    "authorization_profile_digest",
                    "registration_selection_digest",
                    "registration_record_digest",
                    "registration_issuer_digest",
                    "adapter_selection_digest",
                    "network_policy_id",
                    "network_policy_digest",
                    "protected_resource_digest",
                    "resource_indicator_digest",
                    "resource_endpoint_binding_digest",
                )
            )
            or type(p["allow_refresh"]) is not bool
            or p["requested_scopes"]
            != (
                ceremony_requested_scopes(
                    registration=registration,
                    proof=proof,
                    resource=p["protected_resource_metadata_record"],
                    allow_refresh=p["allow_refresh"],
                    previous_scopes=p["previously_granted_scopes"],
                    scope_request_policy=p.get("scope_request_policy"),
                )
                if recorded_scope_fields
                # Earlier canonical reviews requested only the registered defaults.
                # Decoding must not apply today's scope policy to their saved consent.
                else registration.payload["default_scopes"]
            )
            or p["bearer_response_guard_digest"] != BEARER_RESPONSE_GUARD_DIGEST
            or not proof.payload["issued_at_epoch_ms"]
            <= v["issued_at_epoch_ms"]
            < v["deadline_epoch_ms"]
            <= proof.payload["expires_at_epoch_ms"]
            or n
            != network_binding(
                proof=proof,
                registration=registration,
                resource_source_digest=n["protected_resource_source_digest"],
                token_policy_digest=n["token_policy_digest"],
            )
            or value_digest(NETWORK_BINDING_SCHEMA_ID, n) != p["network_binding_digest"]
        ):
            _invalid()
        object.__setattr__(self, "payload", payload)
        object.__setattr__(self, "_digest_witness", owned_json_witness(payload))

    @property
    def digest(self):
        if value_digest is _CEREMONY_ENCODER and owned_json_unchanged(
            self._digest_witness, self.payload
        ):
            if self._digest_value is None:
                object.__setattr__(
                    self, "_digest_value", value_digest(CEREMONY_APPROVAL_SCHEMA_ID, self.payload)
                )
            return self._digest_value
        return value_digest(CEREMONY_APPROVAL_SCHEMA_ID, self.payload)

    @property
    def state(self):
        return ExternalApprovalState(self.payload["state"], self.payload["revision"])

    def transition(self, *, expected, successor, presenter_proof_digest=None):
        return transition_approval(self, expected, successor, presenter_proof_digest)

    def require_discovery(self, *, operation, discovery_approval, effects):
        """Replay joins prior canonical facts; no mutable registry or current clock is read."""
        if type(discovery_approval) is not OAuthMetadataDiscoveryApproval:
            _invalid()
        p = self.payload["parents"]
        if discovery_approval.digest != p["discovery_approval_digest"] or any(
            p[k] != discovery_approval.payload["parents"][k] for k in DISCOVERY_PARENT_FIELDS
        ):
            _invalid()
        proof = OAuthIssuerSelectionProof(p["issuer_selection_record"])
        found = tuple(
            e
            for e in effects
            if e.record.payload["effect_id"] == proof.payload["metadata_effect_id"]
        )
        if len(found) != 1 or found[0].state.stage != "traced" or found[0].candidates is None:
            _invalid()
        server = found[0]
        proof.require_parents(
            operation=operation,
            approval=discovery_approval,
            registration=OAuthClientRegistration(p["registration_record"]),
            candidates=server.candidates,
            server_effect=server.record,
            trace=server.trace,
        )
        if (
            p["network_binding"]["protected_resource_source_digest"]
            != server.candidates.payload["protected_resource_metadata_record"][
                "source_document_digest"
            ]
        ):
            _invalid()
