from __future__ import annotations

import time
from collections.abc import Callable

from authlib.oauth2.rfc9068.claims import JWTAccessTokenClaims
from joserfc import jwt
from joserfc.jwk import KeySet

from branespace.app.runtime.managed.issuer_transport import issuer_client, issuer_document

from .config import ManagedAuthenticationError, OidcClientConfiguration
from .identity import VerifiedAccessIdentity


class ManagedAccessTokenVerifier:
    """Strict RFC 9068 identity proof; claims confer no Core resource roles.

    Every verification fetches the configured issuer's metadata and signing keys.
    Issuer unavailability fails closed. This is signing-key freshness, not proof
    of immediate remote account/token revocation. The admitted signed token has
    a maximum 300-second lifetime; Core membership and resource permission must
    still be checked at each release/dispatch authorization point.
    """

    def __init__(
        self, configuration: OidcClientConfiguration, *, clock: Callable[[], float] = time.time
    ) -> None:
        if configuration.resource is None:
            raise ManagedAuthenticationError("A managed API resource must be configured.")
        self.configuration = configuration
        self._clock = clock

    def verify(self, authorization_header: str | None) -> VerifiedAccessIdentity:
        try:
            if not isinstance(authorization_header, str) or not authorization_header.startswith(
                "Bearer "
            ):
                raise ManagedAuthenticationError("A managed API bearer is required.")
            encoded = authorization_header.removeprefix("Bearer ")
            if not encoded or len(encoded) > 32_768 or any(char.isspace() for char in encoded):
                raise ManagedAuthenticationError("The managed API bearer is invalid.")
            with issuer_client(self.configuration) as client:
                metadata = issuer_document(client, self.configuration.discovery_url)
                if metadata.get("issuer") != self.configuration.issuer:
                    raise ManagedAuthenticationError("The issuer does not match configured trust.")
                jwks_uri = self.configuration.validate_endpoint(metadata.get("jwks_uri"))
                keys = issuer_document(client, jwks_uri)
            decoded = jwt.decode(
                encoded,
                KeySet.import_key_set(keys),
                algorithms=[self.configuration.signing_algorithm],
            )
            if decoded.header.get("typ") not in {"at+jwt", "application/at+jwt"}:
                raise ManagedAuthenticationError("The token is not an API access token.")
            claims = JWTAccessTokenClaims(
                decoded.claims,
                decoded.header,
                options={
                    "iss": {"essential": True, "value": self.configuration.issuer},
                    "aud": {"essential": True, "value": self.configuration.resource},
                    "client_id": {"essential": True, "value": self.configuration.client_id},
                    "sub": {"essential": True},
                    "jti": {"essential": True},
                    "iat": {"essential": True},
                    "exp": {"essential": True},
                    "scope": {"essential": True},
                },
            )
            now = int(self._clock())
            claims.validate(now=now, leeway=0)
            subject, issued_at, expires_at = claims["sub"], claims["iat"], claims["exp"]
            if not isinstance(subject, str) or not subject or len(subject) > 255:
                raise ManagedAuthenticationError("The access token subject is invalid.")
            if (
                not isinstance(claims["scope"], str)
                or "branespace:connect" not in claims["scope"].split()
            ):
                raise ManagedAuthenticationError(
                    "The access token has no managed connection scope."
                )
            if any(type(value) is not int for value in (issued_at, expires_at)):
                raise ManagedAuthenticationError("The access token times are invalid.")
            if (
                not issued_at
                <= now
                < expires_at
                <= issued_at + self.configuration.proof_max_age_seconds
            ):
                raise ManagedAuthenticationError("The access token exceeds the admitted lifetime.")
            return VerifiedAccessIdentity(
                self.configuration.context_id,
                self.configuration.issuer,
                subject,
                self.configuration.resource,
                self.configuration.client_id,
                issued_at,
                expires_at,
            )
        except ManagedAuthenticationError:
            raise
        except Exception:
            raise ManagedAuthenticationError("Managed API identity verification failed.") from None
