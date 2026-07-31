from __future__ import annotations

import hmac
import secrets
import threading
import time
from collections.abc import Callable

from .dtos import (
    HANDOFF_AUTHORIZATION_SCHEME,
    HANDOFF_CONSUMED_STATE,
    HANDOFF_EXPIRED_STATE,
    HANDOFF_INVALID_STATE,
    HANDOFF_REDEEMED_STATE,
    ShellAuthorityHandoffResult,
    ShellAuthorityHandoffValidationError,
    require_secret_like_string,
    require_url_safe_handoff_code,
)

DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS = 300
SHELL_AUTHORITY_HANDOFF_CODE_BYTES = 32


class InMemoryShellAuthorityHandoffCommand:
    def __init__(
        self,
        *,
        authority_token: str,
        handoff_code: str | None = None,
        ttl_seconds: int = DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS,
        now: Callable[[], float] | None = None,
    ) -> None:
        self._authority_token = require_secret_like_string("authority_token", authority_token)
        self._handoff_code = require_url_safe_handoff_code(
            "handoff_code",
            generate_shell_authority_handoff_code() if handoff_code is None else handoff_code,
        )
        self._ttl_seconds = require_positive_ttl_seconds(ttl_seconds)
        self._now = now or time.monotonic
        self._expires_at = self._now() + self._ttl_seconds
        self._consumed = False
        self._lock = threading.Lock()

    @property
    def handoff_code(self) -> str:
        return self._handoff_code

    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffResult:
        try:
            candidate = require_url_safe_handoff_code("handoff_code", handoff_code)
        except ShellAuthorityHandoffValidationError:
            return invalid_handoff_result()

        with self._lock:
            if not hmac.compare_digest(candidate, self._handoff_code):
                return invalid_handoff_result()
            if self._consumed:
                return ShellAuthorityHandoffResult(
                    result_state=HANDOFF_CONSUMED_STATE,
                    result_reason="shell authority handoff was already consumed.",
                )
            if self._now() >= self._expires_at:
                return ShellAuthorityHandoffResult(
                    result_state=HANDOFF_EXPIRED_STATE,
                    result_reason="shell authority handoff expired.",
                )

            self._consumed = True
            return ShellAuthorityHandoffResult(
                result_state=HANDOFF_REDEEMED_STATE,
                result_reason="shell authority handoff redeemed.",
                authorization_scheme=HANDOFF_AUTHORIZATION_SCHEME,
                authority_token=self._authority_token,
            )


def invalid_handoff_result() -> ShellAuthorityHandoffResult:
    return ShellAuthorityHandoffResult(
        result_state=HANDOFF_INVALID_STATE,
        result_reason="shell authority handoff rejected.",
    )


def generate_shell_authority_handoff_code() -> str:
    return secrets.token_urlsafe(SHELL_AUTHORITY_HANDOFF_CODE_BYTES)


def require_positive_ttl_seconds(value: int) -> int:
    if not isinstance(value, int) or value <= 0:
        raise ShellAuthorityHandoffValidationError("ttl_seconds must be a positive integer.")
    return value
