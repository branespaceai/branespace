"""Private local-surface authority and presenter composition for ADR-123."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import RFC_4122, UUID

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    _SequentialRunWebPresenterContext,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterSessionBinding,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_ACTOR_ID,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.computer_delegation_policy import (
    computer_delegation_deadline,
)

from .challenge import (
    SequentialRunInitialChallengePreparationState,
)
from .results import (
    LocalCliSequentialRunPreparationReason,
    LocalCliSequentialRunPreparationResult,
    LocalHttpSequentialRunPreparationReason,
    LocalHttpSequentialRunPreparationResult,
    PreparedLocalCliSequentialRun,
    PreparedLocalHttpSequentialRun,
    _http_preparation_reason,
    _preparation_reason,
)


@dataclass(frozen=True, slots=True)
class _SequentialPreparationSurface:
    command_origin: str
    authority_scope: str | None
    presenter_id: str
    approval_method: str
    presenter_session_id: str | None
    shell_origin: str | None
    presenter_registry: InMemoryWebShellPresenterRegistry | None
    remote: object | None = None


_LOCAL_CLI_SURFACE = _SequentialPreparationSurface(
    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    authority_scope=None,
    presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    presenter_session_id=None,
    shell_origin=None,
    presenter_registry=None,
)


def _local_http_surface(
    *,
    verified_authority_scope: object,
    shell_origin: object,
    presenter_registry: object,
    presenter_session_id: object,
    computer_predicates: object,
) -> _SequentialPreparationSurface:
    scope = _exact_authority_scope(verified_authority_scope)
    if presenter_session_id is None:
        if shell_origin is not None or presenter_registry is not None:
            raise ValueError("HTTP-selected CLI presentation carries no Web presenter context.")
        if isinstance(computer_predicates, str | bytes) or not isinstance(
            computer_predicates,
            Sequence,
        ):
            raise ValueError("HTTP computer predicates are unavailable.")
        if not computer_predicates or any(
            not isinstance(predicate, Mapping)
            or predicate.get("approval_requirement") != "run_delegated"
            for predicate in computer_predicates
        ):
            raise ValueError("HTTP-selected CLI presentation requires run delegation.")
        return _SequentialPreparationSurface(
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope=scope,
            presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
            approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
            presenter_session_id=None,
            shell_origin=None,
            presenter_registry=None,
        )
    session_id = _canonical_uuid("presenter_session_id", presenter_session_id)
    if (
        type(shell_origin) is not str
        or type(presenter_registry) is not InMemoryWebShellPresenterRegistry
    ):
        raise ValueError("Web presentation requires exact host-owned context.")
    return _SequentialPreparationSurface(
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=scope,
        presenter_id=SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
        approval_method=SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
        presenter_session_id=session_id,
        shell_origin=shell_origin,
        presenter_registry=presenter_registry,
    )


def _surface_authority_scope(
    surface: _SequentialPreparationSurface,
    *,
    app_home: Path,
) -> str:
    expected = f"app_home:{app_home}"
    if surface.command_origin == "remote.channel":
        from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority
        from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
            REMOTE_RUN_APPROVAL_METHOD,
            REMOTE_RUN_PRESENTER_ID,
        )

        if (
            type(surface.remote) is not _RemoteTurnAuthority
            or surface.remote.home != app_home
            or surface.authority_scope != expected
            or surface.presenter_id != REMOTE_RUN_PRESENTER_ID
            or surface.approval_method != REMOTE_RUN_APPROVAL_METHOD
            or surface.presenter_session_id != surface.remote.session.presenter_session_id
            or surface.presenter_registry is not None
            or surface.shell_origin is not None
        ):
            raise ValueError("remote preparation surface is unavailable.")
        surface.remote.require_current()
        return expected
    if surface.remote is not None:
        raise ValueError("local preparation cannot carry remote authority.")
    if surface.command_origin == LOCAL_CLI_COMMAND_ORIGIN:
        if surface != _LOCAL_CLI_SURFACE:
            raise ValueError("local CLI preparation surface is invalid.")
        return expected
    if surface.command_origin != LOCAL_HTTP_COMMAND_ORIGIN or surface.authority_scope != expected:
        raise ValueError("local HTTP authority scope does not name this app home.")
    return expected


def _resolve_presenter_session(
    surface: _SequentialPreparationSurface,
    *,
    mounted_runtime: MountedPluginRuntime,
    challenge_expires: datetime,
    delegation_lifetime_seconds: int,
    preliminary=False,
    storage_session=None,
) -> WebShellPresenterSessionBinding | None:
    if surface.remote is not None:
        _surface_authority_scope(surface, app_home=surface.remote.home)
        if (
            surface.remote.route.host_generation
            != mounted_runtime.computer_resources.host_generation_id
        ):
            raise ValueError("remote presenter generation changed.")
        return surface.remote.require_current()
    if surface.presenter_session_id is None:
        return None
    registry = surface.presenter_registry
    if (
        type(registry) is not InMemoryWebShellPresenterRegistry
        or type(surface.shell_origin) is not str
        or type(surface.authority_scope) is not str
    ):
        raise ValueError("Web presenter session context is unavailable.")
    minimum_expiry = computer_delegation_deadline(challenge_expires, delegation_lifetime_seconds)
    binding = registry.resolve_active_successor(
        preliminary=preliminary,
        storage_session=storage_session,
        presenter_session_id=surface.presenter_session_id,
        shell_origin=surface.shell_origin,
        actor_id=SEQUENTIAL_RUN_ACTOR_ID,
        authority_scope=surface.authority_scope,
        host_generation_id=mounted_runtime.computer_resources.host_generation_id,
        minimum_expires_at=_format_utc_second(minimum_expiry),
    )
    if (
        type(binding) is not WebShellPresenterSessionBinding
        or binding.shell_origin != surface.shell_origin
        or binding.actor_id != SEQUENTIAL_RUN_ACTOR_ID
        or binding.authority_scope != surface.authority_scope
        or binding.host_generation_id != mounted_runtime.computer_resources.host_generation_id
    ):
        raise ValueError("Web presenter session is unavailable.")
    # The active binding proves current liveness only. Preserve the request
    # selector as the owner root so later custody can follow this same chain.
    return WebShellPresenterSessionBinding(
        presenter_session_id=surface.presenter_session_id,
        shell_origin=binding.shell_origin,
        actor_id=binding.actor_id,
        authority_scope=binding.authority_scope,
        host_generation_id=binding.host_generation_id,
        issued_at=binding.issued_at,
        expires_at=binding.expires_at,
    )


def _web_presenter_context(
    surface: _SequentialPreparationSurface,
    *,
    presenter_session: WebShellPresenterSessionBinding | None,
) -> _SequentialRunWebPresenterContext | None:
    if presenter_session is None or surface.remote is not None:
        return None
    return _SequentialRunWebPresenterContext(
        registry=surface.presenter_registry,
        session=presenter_session,
        shell_origin=surface.shell_origin,
    )


def _surface_result(
    surface: _SequentialPreparationSurface,
    state: SequentialRunInitialChallengePreparationState,
    *,
    prepared: PreparedLocalCliSequentialRun | PreparedLocalHttpSequentialRun | None = None,
    reason: LocalCliSequentialRunPreparationReason | None = None,
) -> LocalCliSequentialRunPreparationResult | LocalHttpSequentialRunPreparationResult:
    if surface.command_origin == LOCAL_CLI_COMMAND_ORIGIN:
        if prepared is not None and type(prepared) is not PreparedLocalCliSequentialRun:
            raise TypeError("local CLI preparation result custody is invalid.")
        return LocalCliSequentialRunPreparationResult(
            state=state,
            reason=_preparation_reason(state) if reason is None else reason,
            prepared=prepared,
        )
    if prepared is not None and type(prepared) is not PreparedLocalHttpSequentialRun:
        raise TypeError("local HTTP preparation result custody is invalid.")
    return LocalHttpSequentialRunPreparationResult(
        state=state,
        reason=(
            _http_preparation_reason(state)
            if reason is None
            else LocalHttpSequentialRunPreparationReason(reason.value)
        ),
        prepared=prepared,
    )


def _http_unavailable_result() -> LocalHttpSequentialRunPreparationResult:
    state = SequentialRunInitialChallengePreparationState.UNAVAILABLE
    return LocalHttpSequentialRunPreparationResult(
        state=state,
        reason=_http_preparation_reason(state),
        prepared=None,
    )


def _exact_authority_scope(value: object) -> str:
    if type(value) is not str or not value or value != value.strip() or "\x00" in value:
        raise ValueError("authority scope is invalid.")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("authority scope is invalid.") from None
    if len(encoded) > 8_192:
        raise ValueError("authority scope is invalid.")
    return value


def _canonical_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} is invalid.")
    try:
        parsed = UUID(value)
    except ValueError:
        raise ValueError(f"{field_name} is invalid.") from None
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError(f"{field_name} is invalid.")
    return value


def _format_utc_second(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


__all__: tuple[str, ...] = ()
