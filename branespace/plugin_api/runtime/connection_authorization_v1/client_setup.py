"""Fixed public-client protocol parsing; no network or authority on import."""

from collections.abc import Mapping, Sequence
from typing import Protocol

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata import (
    OAuthPublicMetadataDocument,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.endpoints import (
    canonical_oauth_endpoint,
    canonical_oauth_issuer,
    oauth_resource_matches_endpoint,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    parse_protocol_json,
    text,
)

from ._private import _PrivateValue
from .client_metadata import validate_client_metadata
from .token import canonical_scopes


class OAuthClientSetupContext(Protocol):
    @property
    def parameters(self) -> Mapping: ...

    def require_operation(self, request) -> None: ...

    def exchange(self, request, body: bytes | None) -> OAuthClientSetupHttpResponse: ...

    def accept(self, request, result: Mapping | None) -> str: ...


def client_registration_parameters(callback_uri, scopes, supports_refresh=True):
    result = {
        "client_name": "Branespace",
        "application_type": "native",
        "redirect_uris": [callback_uri],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"]
        if supports_refresh
        else ["authorization_code"],
        "response_types": ["code"],
    }
    if scopes:
        result["scope"] = " ".join(scopes)
    return result


def encode_client_registration(callback_uri, scopes, supports_refresh=True):
    return canonical_json_bytes(
        client_registration_parameters(callback_uri, scopes, supports_refresh)
    )


def parse_client_setup_result(
    *, role, source_uri, status, body, endpoint, callback_uri, metadata=None, discovery=None
):
    """Retain only admitted public fields. Never serialize a remote error body."""
    if role == "client_metadata":
        return validate_client_metadata(
            uri=source_uri, callback_uri=callback_uri, status=status, body=body
        )
    if role != "registration" and status == 404:
        return None
    if status not in ((200, 201) if role == "registration" else (200,)):
        raise ValueError("client_setup_response_unavailable")
    raw = parse_protocol_json(body, maximum_bytes=131_072)
    if not isinstance(raw, Mapping):
        raise ValueError("client_setup_response_invalid")
    if role in ("protected_resource", "authorization_server"):
        document = OAuthPublicMetadataDocument.from_bytes(
            body, metadata_role=role, source_uri=source_uri, discovery=discovery
        )
        public = dict(document.payload["public_document"])
        if role == "protected_resource":
            if not oauth_resource_matches_endpoint(public["resource"], endpoint):
                raise ValueError("client_setup_resource_mismatch")
            return bounded_value(
                {
                    **public,
                    **({"discovery_document": document.payload} if discovery is not None else {}),
                }
            )
        issuer = metadata.get("selected_issuer", metadata["authorization_servers"][0])
        if (
            issuer not in metadata["authorization_servers"]
            or public["issuer"] != canonical_oauth_issuer(issuer)
            or "S256" not in public.get("code_challenge_methods_supported", ())
            or "none" not in public.get("token_endpoint_auth_methods_supported", ())
            or "code" not in public["response_types_supported"]
            or "authorization_code"
            not in public.get("grant_types_supported", ("authorization_code", "implicit"))
        ):
            raise ValueError("client_setup_profile_unsupported")
        registration = (
            canonical_oauth_endpoint(raw["registration_endpoint"])
            if "registration_endpoint" in raw
            else None
        )
        if registration != raw.get("registration_endpoint"):
            raise ValueError("client_setup_registration_endpoint_invalid")
        challenge = (
            metadata.get("discovery_document", {}).get("discovery", {}).get("challenge") or {}
        )
        return bounded_value(
            {
                "issuer": public["issuer"],
                "resource": metadata["resource"],
                "authorization_endpoint": public["authorization_endpoint"],
                "token_endpoint": public["token_endpoint"],
                "registration_endpoint": registration,
                "scopes": canonical_scopes(
                    " ".join(challenge.get("scopes", metadata.get("scopes_supported", ())))
                ),
                "client_metadata_document_supported": public.get(
                    "client_id_metadata_document_supported", False
                ),
                "supports_refresh": "refresh_token" in public.get("grant_types_supported", ()),
                "offline_access_supported": "offline_access" in public.get("scopes_supported", ()),
                "discovery_document": document.payload,
            }
        )
    if role != "registration" or any(
        k in raw for k in ("client_secret", "registration_access_token")
    ):
        raise ValueError("client_setup_public_response_required")
    client_id = text(raw.get("client_id"), 1024)
    if any(not 33 <= ord(c) <= 126 for c in client_id):
        raise ValueError("client_setup_client_id_invalid")
    expected = client_registration_parameters(
        callback_uri, metadata["scopes"], metadata.get("supports_refresh", True)
    )
    # Omitted fields retain the exact request under RFC 7591. Returned metadata
    # may not replace our callback, authentication, grants or requested scopes.
    for name, value in expected.items():
        if name in raw:
            actual = raw[name]
            if name == "client_name":
                text(actual, 255)
                continue
            if name == "scope":
                if not set(canonical_scopes(actual)) <= set(metadata["scopes"]):
                    raise ValueError("client_setup_registration_scope_mismatch")
                continue
            if name in ("redirect_uris", "grant_types", "response_types"):
                if (
                    not isinstance(actual, Sequence)
                    or isinstance(actual, str)
                    or (
                        not set(actual) <= set(value) or "authorization_code" not in actual
                        if name == "grant_types"
                        else sorted(actual) != sorted(value)
                    )
                ):
                    raise ValueError("client_setup_registration_mismatch")
            elif actual != value:
                raise ValueError("client_setup_registration_mismatch")
    if "scope" in raw and not set(canonical_scopes(raw["scope"])) <= set(metadata["scopes"]):
        raise ValueError("client_setup_registration_scope_mismatch")
    return bounded_value(
        {
            "client_id": client_id,
            **({"scopes": canonical_scopes(raw["scope"])} if "scope" in raw else {}),
        }
    )


class OAuthClientSetupHttpResponse(_PrivateValue):
    def __init__(self, request, *, status, body, discovery=None):
        self._request, self._status, self._body = request, status, body
        self.discovery = discovery

    def consume_for(self, request):
        if self._request is None or self._request != request:
            raise ValueError("client_setup_response_unavailable")
        result = self._status, self._body
        self.close()
        return result

    def close(self):
        self._request = self._status = self._body = None
        self.discovery = None
