from __future__ import annotations

from dataclasses import dataclass


class LocalHttpCommandAuthorityValidationError(ValueError):
    """Raised when local HTTP authority input violates invariants."""


@dataclass(frozen=True)
class LocalHttpCommandAuthorityDecision:
    allowed: bool
    reason: str
    authority_scope: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.allowed, bool):
            raise LocalHttpCommandAuthorityValidationError("allowed must be a bool.")
        object.__setattr__(self, "reason", require_non_empty("reason", self.reason))
        if self.authority_scope is not None:
            object.__setattr__(
                self,
                "authority_scope",
                require_non_empty("authority_scope", self.authority_scope),
            )


def require_non_empty(field_name: str, value: str | None) -> str:
    if not isinstance(value, str):
        raise LocalHttpCommandAuthorityValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise LocalHttpCommandAuthorityValidationError(f"{field_name} must not be empty or padded.")
    return value
