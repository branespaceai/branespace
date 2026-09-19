"""Deterministic public resource/endpoint projections; no authority or generation minting."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from branespace.kernel.domain.substrate.connections import validate_dotted_identifier
from branespace.kernel.domain.tools.agent.declarations.facets import (
    AgentToolRemoteEndpointProjection,
)

from .effects import OAUTH_AUTHORIZATION_PROFILE_ID
from .endpoints import (
    canonical_oauth_endpoint,
    canonical_oauth_issuer,
    oauth_resource_matches_endpoint,
)
from .profile import STANDARD_OAUTH_AUTHORIZATION_PROFILE
from .registration import OAuthClientRegistration
from .selections import OAuthClientRegistrationSelection
from .values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    text,
    value_digest,
)

INDICATOR_SCHEMA_ID = "connection.authorization.oauth.resource_indicator.v1"
ENDPOINT_SCHEMA_ID = "connection.authorization.oauth.endpoint_projection.v1"
BINDING_SCHEMA_ID = "connection.authorization.oauth.resource_endpoint_binding.v1"
MATCH_POLICY_ID = "connection.authorization.oauth.same_origin_segment_path.v1"
INDICATOR_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "authorization_profile_id",
        "authorization_profile_digest",
        "audience_mechanism",
        "registration_selection_digest",
        "registration_record_digest",
        "protected_resource",
        "protected_resource_digest",
    )
)
ENDPOINT_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "connection_type_id",
        "connection_type_declaration_digest",
        "endpoint_field_projection_digest",
        "endpoint",
        "endpoint_digest",
    )
)
BINDING_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "authorization_id",
        "generation",
        "connection_binding_digest",
        "registration_selection_digest",
        "registration_record_digest",
        "authorization_profile_id",
        "authorization_profile_digest",
        "protected_resource_digest",
        "audience_mechanism",
        "resource_indicator_digest",
        "endpoint_projection_digest",
        "endpoint_digest",
        "match_policy_id",
        "canonical_origin_digest",
        "resource_path_digest",
        "endpoint_path_digest",
    )
)


def _invalid():
    raise OAuthContractValidationError("oauth_resource_binding_invalid")


def _checked(payload, schema_id, fields):
    v = record(bounded_value(payload, maximum_bytes=8192), fields)
    if (
        v["schema_id"] != schema_id
        or type(v["schema_version"]) is not int
        or v["schema_version"] != 1
    ):
        _invalid()
    for field in fields:
        if field.endswith("_digest"):
            digest(v[field])
    return v


def _profile(v):
    if (
        v["authorization_profile_id"] != OAUTH_AUTHORIZATION_PROFILE_ID
        or v["authorization_profile_digest"] != STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest
        or v["audience_mechanism"] != "rfc8707_single_resource"
    ):
        _invalid()


def oauth_protected_resource_digest(resource):
    if canonical_oauth_endpoint(resource) != resource:
        _invalid()
    return value_digest(
        "connection.authorization.oauth.protected_resource.v1",
        {"schema_version": 1, "protected_resource": resource},
    )


def oauth_registration_issuer_digest(issuer):
    if canonical_oauth_issuer(issuer) != issuer:
        _invalid()
    return value_digest(
        "connection.authorization.oauth.registration_issuer.v1",
        {"schema_version": 1, "issuer": issuer},
    )


def oauth_endpoint_digest(endpoint):
    if canonical_oauth_endpoint(endpoint) != endpoint:
        _invalid()
    return value_digest("connection.endpoint.v1", {"schema_version": 1, "endpoint": endpoint})


@dataclass(frozen=True, slots=True, repr=False)
class OAuthResourceIndicator:
    payload: object

    def __post_init__(self):
        v = _checked(self.payload, INDICATOR_SCHEMA_ID, INDICATOR_FIELDS)
        _profile(v)
        if v["protected_resource_digest"] != oauth_protected_resource_digest(
            v["protected_resource"]
        ):
            _invalid()
        object.__setattr__(self, "payload", bounded_value(v, maximum_bytes=8192))

    @property
    def digest(self):
        return value_digest(INDICATOR_SCHEMA_ID, self.payload)

    @classmethod
    def from_registration(cls, registration, selection):
        if (
            type(registration) is not OAuthClientRegistration
            or type(selection) is not OAuthClientRegistrationSelection
        ):
            _invalid()
        r, s = registration.payload, selection.payload
        if s["registration_record_digest"] != registration.digest or any(
            s[k] != r[k]
            for k in (
                "registration_id",
                "connection_type_id",
                "connection_type_declaration_digest",
                "authorization_profile_id",
                "authorization_profile_digest",
            )
        ):
            _invalid()
        return cls(
            {
                "schema_id": INDICATOR_SCHEMA_ID,
                "schema_version": 1,
                **{
                    k: r[k]
                    for k in (
                        "authorization_profile_id",
                        "authorization_profile_digest",
                        "audience_mechanism",
                        "protected_resource",
                    )
                },
                "registration_selection_digest": selection.digest,
                "registration_record_digest": registration.digest,
                "protected_resource_digest": oauth_protected_resource_digest(
                    r["protected_resource"]
                ),
            }
        )


@dataclass(frozen=True, slots=True, repr=False)
class OAuthEndpointProjection:
    payload: object

    def __post_init__(self):
        v = _checked(self.payload, ENDPOINT_SCHEMA_ID, ENDPOINT_FIELDS)
        text(v["connection_type_id"], 255)
        try:
            validate_dotted_identifier("connection_type_id", v["connection_type_id"])
        except ValueError:
            _invalid()
        if v["endpoint_digest"] != oauth_endpoint_digest(v["endpoint"]):
            _invalid()
        object.__setattr__(self, "payload", bounded_value(v, maximum_bytes=8192))

    @property
    def digest(self):
        return value_digest(ENDPOINT_SCHEMA_ID, self.payload)

    @classmethod
    def from_remote_projection(cls, projection):
        if type(projection) is not AgentToolRemoteEndpointProjection or (
            projection.payload["authentication_class"] != "oauth_bearer"
            or projection.payload["transport_class"] != "streamable_http"
        ):
            _invalid()
        return cls(
            {
                "schema_id": ENDPOINT_SCHEMA_ID,
                **{
                    k: projection.payload[k]
                    for k in ENDPOINT_FIELDS - {"schema_id", "endpoint_digest"}
                },
                "endpoint_digest": projection.endpoint_digest,
            }
        )

    def require_remote_projection(self, projection):
        if self != self.from_remote_projection(projection):
            _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class OAuthResourceEndpointBinding:
    payload: object

    def __post_init__(self):
        v = _checked(self.payload, BINDING_SCHEMA_ID, BINDING_FIELDS)
        _profile(v)
        identity(v["authorization_id"])
        if (
            type(v["generation"]) is not int
            or not 1 <= v["generation"] < 2**63
            or v["match_policy_id"] != MATCH_POLICY_ID
        ):
            _invalid()
        object.__setattr__(self, "payload", bounded_value(v, maximum_bytes=8192))

    @property
    def digest(self):
        return value_digest(BINDING_SCHEMA_ID, self.payload)

    @classmethod
    def from_parents(
        cls,
        *,
        authorization_id,
        generation,
        connection_binding_digest,
        indicator,
        endpoint_projection,
    ):
        if (
            type(indicator) is not OAuthResourceIndicator
            or type(endpoint_projection) is not OAuthEndpointProjection
        ):
            _invalid()
        i, e = indicator.payload, endpoint_projection.payload
        if not oauth_resource_matches_endpoint(i["protected_resource"], e["endpoint"]):
            _invalid()
        resource, endpoint = urlsplit(i["protected_resource"]), urlsplit(e["endpoint"])
        return cls(
            {
                "schema_id": BINDING_SCHEMA_ID,
                "schema_version": 1,
                "authorization_id": authorization_id,
                "generation": generation,
                "connection_binding_digest": connection_binding_digest,
                **{
                    k: i[k]
                    for k in (
                        "registration_selection_digest",
                        "registration_record_digest",
                        "authorization_profile_id",
                        "authorization_profile_digest",
                        "protected_resource_digest",
                        "audience_mechanism",
                    )
                },
                "resource_indicator_digest": indicator.digest,
                "endpoint_projection_digest": endpoint_projection.digest,
                "endpoint_digest": e["endpoint_digest"],
                "match_policy_id": MATCH_POLICY_ID,
                "canonical_origin_digest": value_digest(
                    "connection.authorization.oauth.canonical_origin.v1",
                    {
                        "scheme": "https",
                        "host": resource.hostname,
                        "effective_port": resource.port or 443,
                    },
                ),
                "resource_path_digest": value_digest(
                    "connection.authorization.oauth.canonical_path.v1", {"path": resource.path}
                ),
                "endpoint_path_digest": value_digest(
                    "connection.authorization.oauth.canonical_path.v1", {"path": endpoint.path}
                ),
            }
        )

    def require_parents(
        self,
        *,
        authorization_id,
        generation,
        connection_binding_digest,
        indicator,
        endpoint_projection,
    ):
        if self != self.from_parents(
            authorization_id=authorization_id,
            generation=generation,
            connection_binding_digest=connection_binding_digest,
            indicator=indicator,
            endpoint_projection=endpoint_projection,
        ):
            _invalid()
