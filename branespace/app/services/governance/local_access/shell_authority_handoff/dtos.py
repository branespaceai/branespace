from __future__ import annotations

from dataclasses import dataclass, field

HANDOFF_AUTHORIZATION_SCHEME = "Bearer"
HANDOFF_REDEEMED_STATE = "redeemed"
HANDOFF_INVALID_STATE = "invalid"
HANDOFF_EXPIRED_STATE = "expired"
HANDOFF_CONSUMED_STATE = "consumed"
URL_SAFE_UNPADDED_HANDOFF_CODE_CHARACTERS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
)


class ShellAuthorityHandoffValidationError(ValueError):
    """Raised when shell authority handoff input violates invariants."""


@dataclass(frozen=True)
class ShellAuthorityHandoffResult:
    result_state: str
    result_reason: str
    authorization_scheme: str | None = None
    authority_token: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "result_state",
            require_secret_like_string("result_state", self.result_state),
        )
        object.__setattr__(
            self,
            "result_reason",
            require_unpadded_text("result_reason", self.result_reason),
        )
        if self.result_state == HANDOFF_REDEEMED_STATE:
            object.__setattr__(
                self,
                "authorization_scheme",
                require_secret_like_string(
                    "authorization_scheme",
                    self.authorization_scheme,
                ),
            )
            object.__setattr__(
                self,
                "authority_token",
                require_secret_like_string("authority_token", self.authority_token),
            )
            return
        if self.authorization_scheme is not None or self.authority_token is not None:
            raise ShellAuthorityHandoffValidationError(
                "failed shell authority handoff results must not carry authority data."
            )


def require_unpadded_text(field_name: str, value: str | None) -> str:
    if not isinstance(value, str):
        raise ShellAuthorityHandoffValidationError(f"{field_name} must be a string.")
    if not value or value != value.strip():
        raise ShellAuthorityHandoffValidationError(f"{field_name} must not be empty or padded.")
    return value


def require_secret_like_string(field_name: str, value: str | None) -> str:
    text = require_unpadded_text(field_name, value)
    if any(character.isspace() for character in text):
        raise ShellAuthorityHandoffValidationError(f"{field_name} must not contain whitespace.")
    return text


def require_url_safe_handoff_code(field_name: str, value: str | None) -> str:
    text = require_secret_like_string(field_name, value)
    if any(character not in URL_SAFE_UNPADDED_HANDOFF_CODE_CHARACTERS for character in text):
        raise ShellAuthorityHandoffValidationError(
            f"{field_name} must contain only URL-safe unpadded characters."
        )
    return text
