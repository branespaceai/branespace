from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class StatusState(StrEnum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"


class StatusValidationError(ValueError):
    """Raised when status data violates the kernel status contract."""


@dataclass(frozen=True)
class StatusCheck:
    name: str
    state: StatusState | str
    detail: str

    def __post_init__(self) -> None:
        require_non_empty("name", self.name)
        object.__setattr__(self, "state", validate_status_state(self.state))
        require_non_empty("detail", self.detail)


@dataclass(frozen=True)
class KernelStatus:
    checks: tuple[StatusCheck, ...]

    def __post_init__(self) -> None:
        try:
            checks = tuple(self.checks)
        except TypeError as exc:
            raise StatusValidationError("checks must be a sequence.") from exc
        for check in checks:
            if not isinstance(check, StatusCheck):
                raise StatusValidationError("checks must contain StatusCheck values.")
        object.__setattr__(self, "checks", checks)

    @property
    def healthy(self) -> bool:
        return all(check.state is StatusState.PASS for check in self.checks)


def require_non_empty(field_name: str, value: str) -> None:
    if not isinstance(value, str):
        raise StatusValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise StatusValidationError(f"{field_name} must not be empty or padded.")


def validate_status_state(value: StatusState | str) -> StatusState:
    if isinstance(value, StatusState):
        return value
    if isinstance(value, str):
        try:
            return StatusState(value)
        except ValueError as exc:
            raise StatusValidationError("state is not supported.") from exc
    raise StatusValidationError("state must be a string.")
