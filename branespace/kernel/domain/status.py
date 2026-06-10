from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class StatusState(StrEnum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True)
class StatusCheck:
    name: str
    state: StatusState
    detail: str

    def __post_init__(self) -> None:
        require_non_empty("name", self.name)
        require_non_empty("detail", self.detail)


@dataclass(frozen=True)
class KernelStatus:
    checks: tuple[StatusCheck, ...]

    @property
    def healthy(self) -> bool:
        return all(check.state is StatusState.PASS for check in self.checks)


def require_non_empty(field_name: str, value: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise ValueError(f"{field_name} must not be empty or padded.")
