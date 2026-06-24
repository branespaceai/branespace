from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class ShellAuthorityHandoffProjection:
    result_state: str
    result_reason: str
    authorization_scheme: str | None = None
    authority_token: str | None = field(default=None, repr=False)


class ShellAuthorityHandoffCommand(Protocol):
    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffProjection:
        raise NotImplementedError
