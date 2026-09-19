from __future__ import annotations

import hmac
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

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
MAX_ACTIVE_SHELL_AUTHORITY_HANDOFFS = 16


@dataclass(slots=True, repr=False)
class _Handoff:
    code: str
    expires_at: float
    consumed: bool = False


class InMemoryShellAuthorityHandoffCommand:
    def __init__(
        self,
        *,
        authority_token: str,
        handoff_code: str | None = None,
        create_initial_handoff: bool = True,
        ttl_seconds: int = DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS,
        now: Callable[[], float] | None = None,
    ) -> None:
        self._authority_token = require_secret_like_string("authority_token", authority_token)
        if type(create_initial_handoff) is not bool or (
            not create_initial_handoff and handoff_code is not None
        ):
            raise ShellAuthorityHandoffValidationError(
                "initial shell authority handoff configuration is invalid."
            )
        initial_code = (
            require_url_safe_handoff_code(
                "handoff_code",
                generate_shell_authority_handoff_code() if handoff_code is None else handoff_code,
            )
            if create_initial_handoff
            else None
        )
        self._ttl_seconds = require_positive_ttl_seconds(ttl_seconds)
        self._now = now or time.monotonic
        self._lock = threading.Lock()
        self._initial_handoff_code = initial_code
        self._handoffs = (
            {
                initial_code: _Handoff(
                    code=initial_code,
                    expires_at=self._now() + self._ttl_seconds,
                )
            }
            if initial_code is not None
            else {}
        )
        self._closed = False

    @property
    def handoff_code(self) -> str:
        if self._initial_handoff_code is None:
            raise ShellAuthorityHandoffValidationError("shell authority handoff is unavailable.")
        return self._initial_handoff_code

    def issue_handoff(self) -> str:
        with self._lock:
            if self._closed:
                raise ShellAuthorityHandoffValidationError(
                    "shell authority handoff registry is unavailable."
                )
            now = self._now()
            self._purge_inactive_locked(now)
            if len(self._handoffs) >= MAX_ACTIVE_SHELL_AUTHORITY_HANDOFFS:
                raise ShellAuthorityHandoffValidationError(
                    "shell authority handoff quota was exceeded."
                )
            for _attempt in range(4):
                code = require_url_safe_handoff_code(
                    "handoff_code", generate_shell_authority_handoff_code()
                )
                if code not in self._handoffs:
                    self._handoffs[code] = _Handoff(
                        code=code,
                        expires_at=now + self._ttl_seconds,
                    )
                    return code
            raise ShellAuthorityHandoffValidationError("shell authority handoff allocation failed.")

    def revoke_handoff(self, handoff_code: str) -> None:
        try:
            exact = require_url_safe_handoff_code("handoff_code", handoff_code)
        except ShellAuthorityHandoffValidationError:
            return
        with self._lock:
            self._handoffs.pop(exact, None)

    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffResult:
        try:
            candidate = require_url_safe_handoff_code("handoff_code", handoff_code)
        except ShellAuthorityHandoffValidationError:
            return invalid_handoff_result()

        with self._lock:
            if self._closed:
                return invalid_handoff_result()
            handoff = next(
                (
                    record
                    for record in self._handoffs.values()
                    if hmac.compare_digest(candidate, record.code)
                ),
                None,
            )
            if handoff is None:
                return invalid_handoff_result()
            if handoff.consumed:
                return ShellAuthorityHandoffResult(
                    result_state=HANDOFF_CONSUMED_STATE,
                    result_reason="shell authority handoff was already consumed.",
                )
            if self._now() >= handoff.expires_at:
                return ShellAuthorityHandoffResult(
                    result_state=HANDOFF_EXPIRED_STATE,
                    result_reason="shell authority handoff expired.",
                )

            handoff.consumed = True
            return ShellAuthorityHandoffResult(
                result_state=HANDOFF_REDEEMED_STATE,
                result_reason="shell authority handoff redeemed.",
                authorization_scheme=HANDOFF_AUTHORIZATION_SCHEME,
                authority_token=self._authority_token,
            )

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._handoffs.clear()

    def _purge_inactive_locked(self, now: float) -> None:
        for code, handoff in tuple(self._handoffs.items()):
            if handoff.consumed or now >= handoff.expires_at:
                self._handoffs.pop(code, None)

    def __repr__(self) -> str:
        return "<InMemoryShellAuthorityHandoffCommand material=redacted>"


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
