from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol


class StorageSetupAuthority(Protocol):
    generation_id: str

    def check_transport(self, origins: Sequence[str], hosts: Sequence[str]) -> bool: ...

    def redeem(
        self, grant: str, origins: Sequence[str], hosts: Sequence[str]
    ) -> dict[str, str] | None: ...

    def authorize(
        self,
        authorizations: Sequence[str],
        origins: Sequence[str],
        hosts: Sequence[str],
    ) -> bool: ...

    def authorize_renewal(
        self,
        authorizations: Sequence[str],
        origins: Sequence[str],
        hosts: Sequence[str],
    ) -> bool: ...

    def renew(
        self,
        authorizations: Sequence[str],
        origins: Sequence[str],
        hosts: Sequence[str],
    ) -> dict[str, str] | None: ...

    def close(self) -> None: ...


class StorageSetupOwner(Protocol):
    def inspect(self) -> dict: ...

    def dispatch(self, operation: str, payload: dict) -> dict: ...

    def request_continue(self, payload: dict) -> dict: ...

    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class StorageSetupServices:
    owner: StorageSetupOwner
    authority: StorageSetupAuthority
    on_continue: Callable[[], None] | None = None
