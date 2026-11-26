"""Pure typed-resource compatibility and fixed protocol commitments; no authority."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from branespace.kernel.domain.governance.credential_response_policy import (
    BEARER_RESPONSE_GUARD_DIGEST,
)

from .effects import OAUTH_AUTHORIZATION_PROFILE_ID
from .endpoints import canonical_oauth_endpoint, oauth_resource_matches_endpoint
from .profile import STANDARD_OAUTH_AUTHORIZATION_PROFILE
from .registration import _identifier
from .values import OAuthContractValidationError, bounded_value, digest, record, value_digest

OAUTH_PROTECTED_RESOURCE_COMPATIBILITY_SCHEMA_ID = (
    "connection.authorization.oauth.protected_resource_compatibility.v1"
)
OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL_ID = (
    "connection.authorization.oauth.protected_resource_context.v1"
)
OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_ID = "oauth_protected_resource_strict.v1"

OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL = bounded_value(
    {
        "schema_id": OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL_ID,
        "schema_version": 1,
        "dispatch_method": "mark_protected_resource_dispatch_started",
        "endpoint_property": "endpoint_projection",
        "endpoint_value": "exact_selected_oauth_endpoint_projection",
        "dispatch_arguments": ["canonical_target", "request_commitment_digest"],
        "dispatch_result": "opaque_single_use_approved_address",
        "token_method": "require_access_token",
        "token_arguments": [],
        "token_precondition": "acknowledged_dispatch_and_consumed_address",
        "response_method": "admit_protected_response",
        "response_arguments": ["bounded_response_bytes"],
        "response_result": "opaque_operation_affine_raw_admission",
        "requests_per_invocation": 1,
        "host_normalized_response_admission": "required_before_release",
        "bearer_response_guard_digest": BEARER_RESPONSE_GUARD_DIGEST,
    }
)
OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL_DIGEST = value_digest(
    OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL_ID,
    OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL,
)
OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY = bounded_value(
    {
        "schema_id": OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_ID,
        "schema_version": 1,
        "scheme": "https",
        "target": "exact_endpoint_origin_and_segment_descendant",
        "userinfo": "forbidden",
        "fragment": "forbidden",
        "ip_literals": "forbidden",
        "redirects": "forbidden",
        "ambient_proxy": "forbidden",
        "dns_fallback": "forbidden",
        "tls": "verified_original_hostname_and_chain",
        "dns": "all_answers_public_and_pinned",
        "maximum_endpoint_bytes": 2048,
        "maximum_dns_answers": 32,
        "maximum_header_bytes": 16384,
        "maximum_raw_response_bytes": 1048576,
        "maximum_request_body_bytes": 1048576,
        "dns_deadline_seconds": 5,
        "connect_tls_deadline_seconds": 10,
        "read_deadline_seconds": 10,
        "bearer_placement": "authorization_header_only",
        "requests_per_invocation": 1,
    }
)
OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_DIGEST = value_digest(
    OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_ID,
    OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY,
)
_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "compatibility_id",
        "provider_id",
        "capability_name",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "connection_type_id",
        "connection_type_declaration_digest",
        "authorization_profile_id",
        "authorization_profile_digest",
        "endpoint_setting_field",
        "client_registration_declaration_id",
        "client_registration_declaration_digest",
        "context_protocol_digest",
        "network_policy_digest",
    )
)


@dataclass(frozen=True, slots=True, repr=False)
class OAuthProtectedResourceCompatibility:
    payload: Mapping

    def __post_init__(self):
        value = record(bounded_value(self.payload, maximum_bytes=8192), _FIELDS)
        if (
            value["schema_id"] != OAUTH_PROTECTED_RESOURCE_COMPATIBILITY_SCHEMA_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["authorization_profile_id"] != OAUTH_AUTHORIZATION_PROFILE_ID
            or value["authorization_profile_digest"] != STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest
            or value["context_protocol_digest"] != OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL_DIGEST
            or value["network_policy_digest"] != OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_DIGEST
        ):
            raise OAuthContractValidationError("oauth_resource_compatibility_invalid")
        for name in _FIELDS - {"schema_id", "schema_version"}:
            (digest if name.endswith("_digest") else _identifier)(value[name])
        object.__setattr__(self, "payload", bounded_value(value, maximum_bytes=8192))

    @property
    def digest(self):
        return value_digest(OAUTH_PROTECTED_RESOURCE_COMPATIBILITY_SCHEMA_ID, self.payload)

    def activated_digest(
        self, *, provider_plugin_id, activated_manifest_digest, runtime_artifact_revision
    ):
        """Bind this inert declaration to the exact activated provider artifact."""
        _identifier(provider_plugin_id)
        digest(activated_manifest_digest)
        digest(runtime_artifact_revision)
        return value_digest(
            OAUTH_PROTECTED_RESOURCE_COMPATIBILITY_SCHEMA_ID + ".activated",
            {
                "descriptor_digest": self.digest,
                "provider_plugin_id": provider_plugin_id,
                "activated_manifest_digest": activated_manifest_digest,
                "runtime_artifact_revision": runtime_artifact_revision,
            },
        )


def require_protected_resource_target(target, *, endpoint):
    """Canonical target and segment confinement; DNS admission remains a host operation."""
    try:
        if type(target) is not str or not 1 <= len(target) <= 2048 or not target.isascii():
            raise ValueError
        base, separator, query = target.partition("?")
        if canonical_oauth_endpoint(base) != base or not oauth_resource_matches_endpoint(
            endpoint, base
        ):
            raise ValueError
        if separator:
            if not query or re.fullmatch(r"[A-Za-z0-9._~!$&'()*+,;=:@/?%\-]+", query) is None:
                raise ValueError
            index = 0
            while index < len(query):
                if query[index] == "%":
                    pair = query[index + 1 : index + 3]
                    if len(pair) != 2 or re.fullmatch(r"[0-9A-F]{2}", pair) is None:
                        raise ValueError
                    byte = int(pair, 16)
                    if (
                        byte <= 32
                        or byte == 127
                        or byte in b"%\\"
                        or chr(byte)
                        in ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
                    ):
                        raise ValueError
                    index += 3
                else:
                    index += 1
        return urlsplit(target)
    except Exception:
        raise OAuthContractValidationError("oauth_resource_target_invalid") from None


def protected_resource_request_commitment(*, method, target, headers, body):
    """Commit an exact one-request HTTP plan without persisting its body or headers."""
    try:
        if (
            type(method) is not str
            or method not in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
            or type(target) is not str
        ):
            raise ValueError
        require_protected_resource_target(target, endpoint=target.partition("?")[0])
        if type(body) is not bytes or len(body) > 1048576 or (method in ("GET", "HEAD") and body):
            raise ValueError
        if not isinstance(headers, Mapping) or len(headers) > 32:
            raise ValueError
        fields = []
        for name, value in headers.items():
            if (
                type(name) is not str
                or re.fullmatch(r"[a-z][a-z0-9-]{0,63}", name) is None
                or name
                in {
                    "authorization",
                    "proxy-authorization",
                    "host",
                    "connection",
                    "content-length",
                    "transfer-encoding",
                    "accept-encoding",
                    "expect",
                    "upgrade",
                    "te",
                    "trailer",
                    "cookie",
                }
                or type(value) is not str
                or not value.isascii()
                or any(not 32 <= ord(char) <= 126 for char in value)
            ):
                raise ValueError
            fields.append((name, value))
        if sum(len(name) + len(value) + 4 for name, value in fields) > 4096:
            raise ValueError
        return value_digest(
            "connection.authorization.oauth.protected_resource_request.v1",
            {
                "method": method,
                "target_digest": value_digest(
                    "connection.authorization.oauth.protected_resource_target.v1",
                    {"target": target},
                ),
                "headers_digest": value_digest(
                    "connection.authorization.oauth.protected_resource_headers.v1",
                    [list(field) for field in sorted(fields)],
                ),
                "body_digest": "sha256:" + hashlib.sha256(body).hexdigest(),
                "body_bytes": len(body),
            },
        )
    except Exception:
        raise OAuthContractValidationError("oauth_resource_request_invalid") from None
