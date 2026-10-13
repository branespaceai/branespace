from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


class ManagedAuthenticationError(ValueError):
    """Bounded public failure; never retain an upstream token or response."""


@dataclass(frozen=True)
class OidcClientConfiguration:
    """Administrator-selected trust, independent of caller claims/discovery."""

    context_id: str
    issuer: str
    discovery_url: str
    client_id: str
    redirect_uri: str
    signing_algorithm: str
    resource: str | None = None
    tls_ca_file: str | None = None
    allow_insecure_loopback: bool = False
    proof_max_age_seconds: int = 300
    login_timeout_seconds: int = 300

    def __post_init__(self) -> None:
        for value in (self.context_id, self.client_id):
            if not isinstance(value, str) or not value or value != value.strip():
                raise ManagedAuthenticationError("Invalid managed identity configuration.")
        if self.signing_algorithm not in {"RS256", "ES256", "PS256"}:
            raise ManagedAuthenticationError("Unsupported configured signing algorithm.")
        for value in (self.proof_max_age_seconds, self.login_timeout_seconds):
            if type(value) is not int or not 1 <= value <= 300:
                raise ManagedAuthenticationError(
                    "Identity lifetime must be between 1 and 300 seconds."
                )
        validate_url(self.issuer, allow_loopback=self.allow_insecure_loopback)
        validate_url(self.discovery_url, allow_loopback=self.allow_insecure_loopback)
        if urlsplit(self.issuer).query or urlsplit(self.discovery_url).query:
            raise ManagedAuthenticationError("Issuer and discovery cannot contain a query.")
        if origin(self.discovery_url) != origin(self.issuer):
            raise ManagedAuthenticationError("Discovery must use the configured issuer origin.")
        validate_url(self.redirect_uri, allow_loopback=True)
        if urlsplit(self.redirect_uri).query:
            raise ManagedAuthenticationError("The registered callback cannot contain a query.")
        if self.resource is not None:
            validate_url(self.resource, allow_loopback=self.allow_insecure_loopback)
            if urlsplit(self.resource).query:
                raise ManagedAuthenticationError("The API resource cannot contain a query.")
        if self.tls_ca_file is not None and (
            not isinstance(self.tls_ca_file, str) or not Path(self.tls_ca_file).is_absolute()
        ):
            raise ManagedAuthenticationError(
                "The issuer CA file must be an explicit absolute path."
            )

    def validate_endpoint(self, endpoint: object) -> str:
        if not isinstance(endpoint, str):
            raise ManagedAuthenticationError("Issuer metadata is incomplete.")
        validate_url(endpoint, allow_loopback=self.allow_insecure_loopback)
        if origin(endpoint) != origin(self.issuer) or urlsplit(endpoint).query:
            raise ManagedAuthenticationError("Issuer endpoint is outside configured trust.")
        return endpoint


def origin(value: str) -> tuple[str, str | None, int | None]:
    parsed = urlsplit(value)
    return parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)


def validate_url(value: str, *, allow_loopback: bool) -> None:
    try:
        parsed = urlsplit(value)
        valid_host = bool(parsed.hostname) and parsed.port != 0
        local_http = False
        if allow_loopback and parsed.scheme == "http" and parsed.hostname:
            local_http = ipaddress.ip_address(parsed.hostname).is_loopback
        valid = valid_host and (parsed.scheme == "https" or local_http)
        if parsed.username or parsed.password or parsed.fragment or value != value.strip():
            valid = False
    except ValueError, TypeError:
        valid = False
    if not valid:
        raise ManagedAuthenticationError("A trusted HTTPS or explicit loopback URL is required.")
