from __future__ import annotations

import json
from collections.abc import Mapping

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus


class FakeHTTPResponse:
    def __init__(self, payload: Mapping[str, object]) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        return False

    def read(self, amount: int = -1) -> bytes:
        return self._body if amount < 0 else self._body[:amount]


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
