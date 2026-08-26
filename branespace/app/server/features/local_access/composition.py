from __future__ import annotations

from branespace.app.services.local_access.shell_authority_handoff import (
    ShellAuthorityHandoffResult,
)
from branespace.app.services.local_access.shell_session_reattachment import (
    InMemoryShellSessionReattachmentRegistry,
    ShellSessionReattachmentMaterial,
    ShellSessionReattachmentProof,
    ShellSessionReattachmentResult,
    ShellSessionReattachmentUnavailableError,
    ShellSessionReattachmentValidationError,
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
    ShellSessionReattachmentMaterialProjection,
    ShellSessionReattachmentResultProjection,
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


class AppShellSessionReattachmentCommand:
    """Expose only registration and one-use proof rotation to the HTTP surface."""

    __slots__ = ("_registry", "_shell_origin")

    def __init__(
        self,
        *,
        registry: InMemoryShellSessionReattachmentRegistry,
        shell_origin: str,
    ) -> None:
        if type(registry) is not InMemoryShellSessionReattachmentRegistry:
            raise TypeError("Shell reattachment registry is invalid.")
        self._registry = registry
        self._shell_origin = shell_origin

    def accepts_shell_origin(self, *, shell_origin: str) -> bool:
        return type(shell_origin) is str and shell_origin == self._shell_origin

    def register(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        presenter_session_id: str,
    ) -> ShellSessionReattachmentMaterialProjection | None:
        try:
            material = self._registry.register(
                presenter_session_id=presenter_session_id,
                shell_origin=shell_origin,
                authority_scope=authority_scope,
            )
        except (
            ShellSessionReattachmentUnavailableError,
            ShellSessionReattachmentValidationError,
        ):
            return None
        return shell_session_reattachment_material_projection(material)

    def reattach(
        self,
        *,
        shell_origin: str,
        proof_payload: dict[str, object],
    ) -> ShellSessionReattachmentResultProjection | None:
        try:
            proof = ShellSessionReattachmentProof.from_payload(proof_payload)
            result = self._registry.reattach(proof=proof, shell_origin=shell_origin)
        except (
            ShellSessionReattachmentUnavailableError,
            ShellSessionReattachmentValidationError,
        ):
            return None
        return shell_session_reattachment_result_projection(result)

    def __repr__(self) -> str:
        return "<App trusted Shell reattachment command material=redacted>"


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


def shell_session_reattachment_material_projection(
    result: ShellSessionReattachmentMaterial,
) -> ShellSessionReattachmentMaterialProjection:
    return ShellSessionReattachmentMaterialProjection(
        schema_id=result.schema_id,
        schema_version=result.schema_version,
        reattachment_id=result.reattachment_id,
        reattachment_key=result.reattachment_key,
        shell_origin=result.shell_origin,
        issued_at=result.issued_at,
        expires_at=result.expires_at,
    )


def shell_session_reattachment_result_projection(
    result: ShellSessionReattachmentResult,
) -> ShellSessionReattachmentResultProjection:
    return ShellSessionReattachmentResultProjection(
        schema_id=result.schema_id,
        schema_version=result.schema_version,
        authorization_scheme=result.authorization_scheme,
        authority_token=result.authority_token,
        presenter_session=web_shell_presenter_session_projection_from_result(
            result.presenter_session
        ),
        reattachment=shell_session_reattachment_material_projection(result.reattachment),
    )
