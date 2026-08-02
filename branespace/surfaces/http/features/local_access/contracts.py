from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)


@dataclass(frozen=True)
class ShellAuthorityHandoffProjection:
    result_state: str
    result_reason: str
    authorization_scheme: str | None = None
    authority_token: str | None = field(default=None, repr=False)


class ShellAuthorityHandoffCommand(Protocol):
    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffProjection:
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class WebShellPresenterSessionProjection:
    presenter_session_id: str
    presenter_session_key: str = field(repr=False)
    shell_origin: str
    actor_id: str
    authority_scope: str = field(repr=False)
    issued_at: str
    expires_at: str
    schema_id: str
    schema_version: int


class WebShellPresenterBootstrapCommand(Protocol):
    def accepts_shell_origin(self, *, shell_origin: str) -> bool: ...

    def redeem(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        bootstrap_payload: dict[str, object],
    ) -> WebShellPresenterSessionProjection | None: ...


class LocalHttpCommandAuthorityVerifier(Protocol):
    @property
    def authority_scope(self) -> str: ...

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision: ...

    def idempotency_key_collides_with_authority(
        self,
        *,
        idempotency_key: str,
    ) -> bool: ...
