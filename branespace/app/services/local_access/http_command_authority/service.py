from __future__ import annotations

import hmac
import secrets

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
    LocalHttpCommandAuthorityValidationError,
    require_non_empty,
)

AUTHORIZATION_BEARER_PREFIX = "Bearer "
LOCAL_HTTP_COMMAND_AUTHORITY_TOKEN_BYTES = 32


class LocalHttpCommandAuthorityVerifier:
    def __init__(self, *, expected_token: str, authority_scope: str) -> None:
        self._expected_token = require_non_empty("expected_token", expected_token)
        self._authority_scope = require_non_empty("authority_scope", authority_scope)

    @property
    def authority_scope(self) -> str:
        return self._authority_scope

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        try:
            candidate_token = bearer_token_from_authorization_header(authorization_header)
        except LocalHttpCommandAuthorityValidationError:
            return LocalHttpCommandAuthorityDecision(
                allowed=False,
                reason="local HTTP command authority rejected.",
            )

        if not hmac.compare_digest(
            candidate_token.encode("utf-8"),
            self._expected_token.encode("utf-8"),
        ):
            return LocalHttpCommandAuthorityDecision(
                allowed=False,
                reason="local HTTP command authority rejected.",
            )

        return LocalHttpCommandAuthorityDecision(
            allowed=True,
            reason="local HTTP command authority accepted.",
            authority_scope=self._authority_scope,
        )

    def idempotency_key_collides_with_authority(
        self,
        *,
        idempotency_key: str,
    ) -> bool:
        authorization_header = f"{AUTHORIZATION_BEARER_PREFIX}{self._expected_token}"
        raw_token_collision = hmac.compare_digest(
            idempotency_key.encode("utf-8"),
            self._expected_token.encode("utf-8"),
        )
        authorization_header_collision = hmac.compare_digest(
            idempotency_key.encode("utf-8"),
            authorization_header.encode("utf-8"),
        )
        return raw_token_collision or authorization_header_collision


def bearer_token_from_authorization_header(value: str | None) -> str:
    if not isinstance(value, str):
        raise LocalHttpCommandAuthorityValidationError("authorization header must be a string.")
    if not value.startswith(AUTHORIZATION_BEARER_PREFIX):
        raise LocalHttpCommandAuthorityValidationError(
            "authorization header must use Bearer scheme."
        )
    token = value.removeprefix(AUTHORIZATION_BEARER_PREFIX)
    if token != token.strip() or not token or any(character.isspace() for character in token):
        raise LocalHttpCommandAuthorityValidationError(
            "bearer token must not be empty, padded, or contain whitespace."
        )
    return token


def generate_local_http_command_authority_token() -> str:
    return secrets.token_urlsafe(LOCAL_HTTP_COMMAND_AUTHORITY_TOKEN_BYTES)


__all__ = [
    "LocalHttpCommandAuthorityVerifier",
    "bearer_token_from_authorization_header",
    "generate_local_http_command_authority_token",
]
