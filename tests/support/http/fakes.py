from __future__ import annotations

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus


class StaticStatusService:
    def __init__(self, status: KernelStatus) -> None:
        self._status = status

    def status(self) -> KernelStatus:
        return self._status


class FakeAuthorityVerifier:
    def __init__(
        self,
        *,
        allowed: bool = True,
        authority_scope: str | None = "local-node:test",
    ) -> None:
        self.allowed = allowed
        self._authority_scope = authority_scope

    @property
    def authority_scope(self) -> str:
        return "local-node:test"

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        return LocalHttpCommandAuthorityDecision(
            allowed=self.allowed,
            reason="allowed" if self.allowed else "invalid authority",
            authority_scope=self._authority_scope,
        )

    def idempotency_key_collides_with_authority(
        self,
        *,
        idempotency_key: str,
    ) -> bool:
        del idempotency_key
        return False


class SimpleAuthorityVerifier:
    def __init__(self, allowed: bool) -> None:
        self._allowed = allowed

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        return LocalHttpCommandAuthorityDecision(
            allowed=self._allowed,
            reason="allowed" if self._allowed else "authority rejected",
            authority_scope="local-node:test" if self._allowed else None,
        )
