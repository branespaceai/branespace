from __future__ import annotations

from branespace.app.services.local_access.shell_authority_handoff import (
    ShellAuthorityHandoffResult,
)
from branespace.app.services.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterSession,
    WebShellPresenterUnavailableError,
    WebShellPresenterValidationError,
)
from branespace.surfaces.http.features.local_access.contracts import (
    ShellAuthorityHandoffProjection,
    WebShellPresenterSessionProjection,
)


class AppShellAuthorityHandoffCommand:
    def __init__(self, *, command: object) -> None:
        self._command = command

    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffProjection:
        result = self._command.redeem(handoff_code=handoff_code)
        if not isinstance(result, ShellAuthorityHandoffResult):
            raise TypeError("shell authority handoff command returned an invalid result.")
        return shell_authority_handoff_projection_from_result(result)


class AppWebShellPresenterBootstrapCommand:
    """Redeem only the exact host-owned presenter bootstrap boundary."""

    __slots__ = (
        "_actor_id",
        "_host_generation_id",
        "_registry",
        "_shell_origin",
    )

    def __init__(
        self,
        *,
        registry: InMemoryWebShellPresenterRegistry,
        shell_origin: str,
        actor_id: str,
        host_generation_id: str,
    ) -> None:
        if type(registry) is not InMemoryWebShellPresenterRegistry:
            raise TypeError("Web Shell presenter registry is invalid.")
        self._registry = registry
        self._shell_origin = shell_origin
        self._actor_id = actor_id
        self._host_generation_id = host_generation_id

    def accepts_shell_origin(self, *, shell_origin: str) -> bool:
        return type(shell_origin) is str and shell_origin == self._shell_origin

    def redeem(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        bootstrap_payload: dict[str, object],
    ) -> WebShellPresenterSessionProjection | None:
        try:
            bootstrap = WebShellPresenterBootstrap.from_payload(bootstrap_payload)
            session = self._registry.redeem(
                bootstrap=bootstrap,
                shell_origin=shell_origin,
                actor_id=self._actor_id,
                authority_scope=authority_scope,
                host_generation_id=self._host_generation_id,
            )
        except WebShellPresenterUnavailableError, WebShellPresenterValidationError:
            return None
        if type(session) is not WebShellPresenterSession:
            raise TypeError("Web Shell presenter session is unavailable.")
        return web_shell_presenter_session_projection_from_result(session)

    def __repr__(self) -> str:
        return "<App Web Shell presenter bootstrap command material=redacted>"


def shell_authority_handoff_projection_from_result(
    result: ShellAuthorityHandoffResult,
) -> ShellAuthorityHandoffProjection:
    return ShellAuthorityHandoffProjection(
        result_state=result.result_state,
        result_reason=result.result_reason,
        authorization_scheme=result.authorization_scheme,
        authority_token=result.authority_token,
    )


def web_shell_presenter_session_projection_from_result(
    result: WebShellPresenterSession,
) -> WebShellPresenterSessionProjection:
    return WebShellPresenterSessionProjection(
        schema_id=result.schema_id,
        schema_version=result.schema_version,
        presenter_session_id=result.presenter_session_id,
        presenter_session_key=result.presenter_session_key,
        shell_origin=result.shell_origin,
        actor_id=result.actor_id,
        authority_scope=result.authority_scope,
        issued_at=result.issued_at,
        expires_at=result.expires_at,
    )
