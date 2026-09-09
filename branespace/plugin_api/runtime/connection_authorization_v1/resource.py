"""Typed protected-resource protocol. Only a host-admitted invocation supplies it."""

from collections.abc import Mapping
from typing import Protocol

from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthEndpointProjection,
)


class OAuthProtectedResourceContext(Protocol):
    @property
    def endpoint_projection(self) -> OAuthEndpointProjection: ...

    def mark_protected_resource_dispatch_started(
        self, canonical_target: str, request_commitment_digest: str
    ) -> object: ...

    def require_access_token(self) -> str: ...

    def admit_protected_response(self, bounded_response_bytes: bytes) -> object: ...


def send_protected_resource_request(
    approved_address: object,
    *,
    method: str,
    target: str,
    headers: Mapping[str, str],
    body: bytes = b"",
) -> tuple[int, bytes]:
    """Consume the opaque address for its exact request; no destination fallback or retry.

    The host transport obtains the one-use token only after address consumption.
    The provider must admit the returned body before parsing it, then return its
    ordinary typed response for independent host validation and admission.
    """
    return approved_address._send_once(method=method, target=target, headers=headers, body=body)
