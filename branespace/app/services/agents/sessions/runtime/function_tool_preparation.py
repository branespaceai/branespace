"""Exact live Profile/computer preparation shared by grant review and Run setup.

All policy selectors are explicit. Preparing roles creates no challenge, grant,
turn, Run or effect. The caller must keep this context open through review or
transfer to the existing initial-consent owner; closing revokes unused custody.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from threading import get_ident

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
    prepare_sequential_run_computer_resource,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation import (
    _bound_memory_selections,
    _prepare_sequential_bound_memory,
    _SequentialBoundMemoryPreparation,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _LOCAL_CLI_SURFACE,
    _local_http_surface,
    _resolve_presenter_session,
    _SequentialPreparationSurface,
    _surface_authority_scope,
    _web_presenter_context,
)
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileToolsChanged,
    PreparedFunctionToolProfile,
    prepare_function_tool_profile,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.direct.queries import (
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeOperationScope,
)
from branespace.app.services.governance.computer_delegation_policy import (
    inspect_computer_delegation_policy,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS,
    SequentialRunChallengeToken,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER

_UNAVAILABLE = "function_tool_run_roles_unavailable"


class FunctionToolRunRolesUnavailable(RuntimeError):
    """Content-free pre-Run refusal; no implied settlement or retry authority."""


class FunctionToolRunRolesToolsChanged(FunctionToolRunRolesUnavailable):
    """Profile preparation stopped because its saved catalog lineage changed."""


@dataclass(frozen=True, slots=True, repr=False)
class PreparedFunctionToolRunRoles:
    profile: PreparedFunctionToolProfile = field(repr=False)
    computer: SequentialRunComputerResourcePreparation = field(repr=False)
    binding: SequentialAgentRunBinding = field(repr=False)
    _scope: PluginRuntimeOperationScope = field(repr=False)
    _surface: _SequentialPreparationSurface = field(repr=False)
    _challenge_expires: datetime = field(repr=False)
    _owner_thread: int
    memory: _SequentialBoundMemoryPreparation | None = field(default=None, repr=False)

    def require_current(self):
        try:
            if self._owner_thread != get_ident():
                raise ValueError
            self._scope._run_while_active(self._require_current)
        except FunctionToolProfileToolsChanged:
            raise FunctionToolRunRolesToolsChanged("profile_tools_changed") from None
        except Exception:
            raise FunctionToolRunRolesUnavailable(_UNAVAILABLE) from None

    def _require_current(self):
        self._require_context_current()
        self.profile.require_binding_current(
            self.binding, computer=self.computer, memory=self.memory
        )

    def _require_context_current(self):
        if self._owner_thread != get_ident():
            raise ValueError
        _require_role_context(self.profile, self.computer, self._surface, self._challenge_expires)

    def __repr__(self):
        return "<private prepared function-tool Run roles>"

    def __copy__(self):
        raise TypeError(_UNAVAILABLE)

    def __deepcopy__(self, memo):
        raise TypeError(_UNAVAILABLE)

    def __reduce_ex__(self, protocol):
        raise TypeError(_UNAVAILABLE)


def _require_role_context(profile, computer, surface, expires):
    if datetime.now(UTC) >= expires:
        raise ValueError
    inspect_computer_delegation_policy(
        storage_provider=runtime_storage_provider(profile.home, profile.agent.generation),
    ).policy.require_permits(
        computer_allowance=computer.policy.payload["computer_allowance"],
        delegation_lifetime_seconds=computer.policy.payload["delegation_lifetime_seconds"],
    )
    _surface_authority_scope(surface, app_home=profile.home)
    _resolve_presenter_session(
        surface,
        mounted_runtime=profile.mounted_runtime,
        challenge_expires=expires,
        delegation_lifetime_seconds=computer.policy.payload["delegation_lifetime_seconds"],
    )


def prepare_function_tool_cli_roles(**selectors):
    """Use the exact controlling-terminal policy, never a caller's presenter label."""
    return _prepare_roles(surface=_LOCAL_CLI_SURFACE, **selectors)


def prepare_function_tool_channel_grants(*, review, **selectors):
    """Local grant inspection only: this preparation cannot start a remote Run."""
    from branespace.app.services.governance.remote_channels.setup import _ChannelGrantReview

    if type(review) is not _ChannelGrantReview:
        raise FunctionToolRunRolesUnavailable(_UNAVAILABLE)
    review.require_current()
    if (selectors.get("preset_id"), selectors.get("expected_revision")) != (
        review.route.configuration.profile_id,
        review.route.configuration.profile_revision,
    ):
        raise FunctionToolRunRolesUnavailable(_UNAVAILABLE)
    surface = _LOCAL_CLI_SURFACE if review.command_origin == "local.cli" else review.surface
    return _prepare_roles(surface=surface, channel_grant_review=review, **selectors)


def prepare_function_tool_remote_roles(*, remote, **selectors):
    from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority
    from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
        REMOTE_RUN_APPROVAL_METHOD,
        REMOTE_RUN_PRESENTER_ID,
    )

    if type(remote) is not _RemoteTurnAuthority:
        raise FunctionToolRunRolesUnavailable(_UNAVAILABLE)
    remote.require_current()
    surface = _SequentialPreparationSurface(
        "remote.channel",
        f"app_home:{remote.home}",
        REMOTE_RUN_PRESENTER_ID,
        REMOTE_RUN_APPROVAL_METHOD,
        remote.session.presenter_session_id,
        None,
        None,
        remote,
    )
    return _prepare_roles(surface=surface, **selectors)


def prepare_function_tool_web_roles(
    *,
    verified_authority_scope,
    shell_origin,
    presenter_registry,
    presenter_session_id,
    **selectors,
):
    """Require the live host-owned Web presenter before computer preparation."""
    try:
        if presenter_session_id is None:
            raise ValueError
        surface = _local_http_surface(
            verified_authority_scope=verified_authority_scope,
            shell_origin=shell_origin,
            presenter_registry=presenter_registry,
            presenter_session_id=presenter_session_id,
            computer_predicates=(),
        )
    except Exception:
        raise FunctionToolRunRolesUnavailable(_UNAVAILABLE) from None
    return _prepare_roles(surface=surface, **selectors)


@contextmanager
def _prepare_roles(
    *,
    surface,
    home,
    plugin_source_roots,
    mounted_runtime,
    preset_id,
    expected_revision,
    predicate_count,
    computer_allowance,
    delegation_lifetime_seconds,
    remote_catalog=None,
    channel_grant_review=None,
):
    with ExitStack() as resources:
        try:
            if type(mounted_runtime) is not MountedPluginRuntime or any(
                type(value) is not int or not 1 <= value <= maximum
                for value, maximum in (
                    (predicate_count, 16),
                    (computer_allowance, MAX_EXACT_INTEGER),
                    (delegation_lifetime_seconds, MAX_EXACT_INTEGER),
                )
            ):
                raise ValueError
            scope = resources.enter_context(mounted_runtime.open_operation_scope())
            profile = scope._run_while_active(
                lambda: prepare_function_tool_profile(
                    home=home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    preset_id=preset_id,
                    expected_revision=expected_revision,
                    remote_catalog=remote_catalog,
                )
            )
            _surface_authority_scope(surface, app_home=profile.home)
            expires = datetime.now(UTC) + timedelta(
                seconds=SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS
            )
            presenter = _resolve_presenter_session(
                surface,
                mounted_runtime=mounted_runtime,
                challenge_expires=expires,
                delegation_lifetime_seconds=delegation_lifetime_seconds,
            )
            catalog = mounted_runtime.computer_resources
            raw = catalog.prepare_resource_for_challenge(
                resource_reference=profile.computer_resource_reference,
                durable_quarantined_physical_resource_lock_ids=(
                    durable_quarantined_computer_resource_lock_ids(
                        home=profile.home,
                        storage_provider=runtime_storage_provider(
                            profile.home, profile.agent.generation
                        ),
                    )
                ),
            )
            # Register cleanup before deriving policy: any later failure must
            # withdraw this exact preparation without invalidating another one.
            resources.callback(catalog.revoke_prepared_resource_for_challenge, raw)
            computer = prepare_sequential_run_computer_resource(
                app_home=profile.home,
                storage_provider=runtime_storage_provider(profile.home, profile.agent.generation),
                catalog=catalog,
                prepared_resource=raw,
                presenter_id=surface.presenter_id
                if channel_grant_review is None
                else channel_grant_review.presenter_id,
                approval_method=surface.approval_method
                if channel_grant_review is None
                else channel_grant_review.approval_method,
                predicate_count=predicate_count,
                computer_allowance=computer_allowance,
                delegation_lifetime_seconds=delegation_lifetime_seconds,
                challenge_token=SequentialRunChallengeToken.generate().to_transport_value(),
                # A local channel grant review retains no Web operation custody.
                # The actual Shell presenter is still checked above and on every
                # currentness check through its preparation surface.
                web_presenter=(
                    _web_presenter_context(surface, presenter_session=presenter)
                    if channel_grant_review is None
                    else None
                ),
                remote_presenter=surface.remote,
                channel_grant_review=channel_grant_review,
            )
            resources.callback(computer._revoke_initial_challenge_preparation)
            document = profile.record.document
            memory = None
            if document.memory_mode.value == "bound":
                selections = _bound_memory_selections(
                    (
                        document.memory_recall_provider_id,
                        document.memory_observe_provider_id,
                        document.memory_scope_id,
                    ),
                    app_home=profile.home,
                    source_roots=profile.source_roots,
                    runtime_snapshot=profile.agent.generation,
                )
                memory = _prepare_sequential_bound_memory(
                    app_home=profile.home,
                    source_roots=profile.source_roots,
                    mounted_runtime=mounted_runtime,
                    worker_facet=profile.agent.role.facet,
                    model_provider_id=document.model_provider_id,
                    model_id=document.model_id,
                    recall_selection=selections[0],
                    observe_selection=selections[1],
                )
                resources.callback(memory.revoke)

            def checked_binding():
                _require_role_context(profile, computer, surface, expires)
                return profile.bind(computer=computer, memory=memory)

            roles = PreparedFunctionToolRunRoles(
                profile,
                computer,
                scope._run_while_active(checked_binding),
                scope,
                surface,
                expires,
                get_ident(),
                memory,
            )
        except FunctionToolProfileToolsChanged:
            raise FunctionToolRunRolesToolsChanged("profile_tools_changed") from None
        except Exception:
            raise FunctionToolRunRolesUnavailable(_UNAVAILABLE) from None
        yield roles
