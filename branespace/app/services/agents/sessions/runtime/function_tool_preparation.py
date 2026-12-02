"""Exact live Profile/computer preparation shared by grant review and Run setup.

All policy selectors are explicit. Preparing roles creates no challenge, grant,
turn, Run or effect. The caller must keep this context open through review or
transfer to the existing initial-consent owner; closing revokes unused custody.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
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
from branespace.app.services.agents.sessions.contracts.errors import preparation_storage_failure
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileToolsChanged,
    FunctionToolProfileToolsExpired,
    PreparedFunctionToolProfile,
    prepare_function_tool_profile,
)
from branespace.app.services.agents.tools.preparation.storage import (
    profile_read_session,
    runtime_storage_provider,
)
from branespace.app.services.computer_executions.approvals.shell_selection import (
    ConversationComputerPlan,
    ShellReviewRequired,
    read_conversation_computer_plan,
)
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
from branespace.kernel.services.permissions.computer_delegation_policy import (
    ComputerDelegationPolicyService,
)

_UNAVAILABLE = "function_tool_run_roles_unavailable"
_PREPARE_PROFILE = prepare_function_tool_profile


class FunctionToolRunRolesUnavailable(RuntimeError):
    """Content-free pre-Run refusal; no implied settlement or retry authority."""


class FunctionToolRunRolesToolsChanged(FunctionToolRunRolesUnavailable):
    """Profile preparation stopped because its saved catalog lineage changed."""


class FunctionToolRunRolesStorageBusy(FunctionToolRunRolesUnavailable):
    """Database admission expired before the destination was ready to accept a turn."""


class FunctionToolRunRolesCatalogExpired(FunctionToolRunRolesUnavailable):
    """New preparation needs explicit freshening of the saved tool catalog."""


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
    _observations: PreparationObservations | None = field(default=None, repr=False, compare=False)
    _conversation_computer_plan: ConversationComputerPlan | None = field(
        default=None, repr=False, compare=False
    )

    def with_conversation_computer_plan(self, *, storage_provider, expected_history):
        resource = self.computer._prepared_resource_for_currentness()
        plan = read_conversation_computer_plan(
            storage_provider=storage_provider,
            expected_history=expected_history,
            descriptor=resource.mounted_resource.descriptor,
            binding=resource.binding,
        )
        return replace(self, _conversation_computer_plan=plan), plan.predicate

    def require_current(self, *, _storage_session=None, _transaction_scope=None, _readiness=None):
        try:
            if self._owner_thread != get_ident() or (
                _transaction_scope is not None and _storage_session is None
            ):
                raise ValueError
            self._scope._run_while_active(
                lambda: self._require_current(
                    storage_session=_storage_session,
                    transaction_scope=_transaction_scope,
                    readiness=_readiness,
                )
            )
        except ShellReviewRequired:
            raise
        except FunctionToolProfileToolsChanged:
            raise FunctionToolRunRolesToolsChanged("profile_tools_changed") from None
        except FunctionToolProfileToolsExpired:
            raise FunctionToolRunRolesCatalogExpired("profile_catalog_expired") from None
        except Exception:
            raise FunctionToolRunRolesUnavailable(_UNAVAILABLE) from None

    def _require_current(
        self, *, storage_session=None, transaction_scope=None, readiness=None, preliminary=False
    ):
        plan = self._conversation_computer_plan
        if plan is not None and plan.review is not None:
            if storage_session is None:
                with profile_read_session(
                    self.profile.home, self.profile.agent.generation
                ) as session:
                    plan.require_current(session)
            else:
                plan.require_current(storage_session)
        if storage_session is not None:
            if transaction_scope is None:
                storage_session.require_coherent_read()
            else:
                storage_session.require_participant_lifetime(transaction_scope)
        with (
            nullcontext()
            if self._observations is None or storage_session is None
            else self._observations.bind_session(storage_session)
        ):
            self._require_context_current(storage_session=storage_session, preliminary=preliminary)
            self.profile.require_binding_current(
                self.binding,
                computer=self.computer,
                memory=self.memory,
                storage_session=storage_session,
                transaction_scope=transaction_scope,
                _readiness=readiness,
                _preliminary=preliminary,
            )

    def _require_context_current(self, *, storage_session=None, preliminary=False):
        if self._owner_thread != get_ident():
            raise ValueError
        _require_role_context(
            self.profile,
            self.computer,
            self._surface,
            self._challenge_expires,
            storage_session=storage_session,
            preliminary=preliminary,
        )

    def __repr__(self):
        return "<private prepared function-tool Run roles>"

    def __copy__(self):
        raise TypeError(_UNAVAILABLE)

    def __deepcopy__(self, memo):
        raise TypeError(_UNAVAILABLE)

    def __reduce_ex__(self, protocol):
        raise TypeError(_UNAVAILABLE)


def _require_role_context(
    profile, computer, surface, expires, *, storage_session=None, preliminary=False
):
    if datetime.now(UTC) >= expires:
        raise ValueError
    policy = (
        inspect_computer_delegation_policy(
            storage_provider=runtime_storage_provider(profile.home, profile.agent.generation),
        )
        if storage_session is None
        else ComputerDelegationPolicyService(storage_session.computer_delegation_policy).inspect()
    )
    policy.policy.require_permits(
        computer_allowance=computer.policy.payload["computer_allowance"],
        delegation_lifetime_seconds=computer.policy.payload["delegation_lifetime_seconds"],
    )
    _surface_authority_scope(surface, app_home=profile.home)
    _resolve_presenter_session(
        surface,
        preliminary=preliminary,
        storage_session=storage_session,
        mounted_runtime=profile.mounted_runtime,
        challenge_expires=expires,
        delegation_lifetime_seconds=computer.policy.payload["delegation_lifetime_seconds"],
    )


def preparation_input_cancellation(*, session_id, routing_attempt_id, idempotency_key, stop):
    from branespace.app.services.agents.tools.preparation.observations import (
        PendingInputCancellation,
    )

    return PendingInputCancellation(session_id, routing_attempt_id, idempotency_key, stop)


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
    _grant_review_only=False,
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
    return _prepare_roles(surface=surface, _grant_review_only=_grant_review_only, **selectors)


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
    _grant_review_only=False,
    _read_cancellation=None,
):
    with ExitStack() as resources:
        try:
            if type(_grant_review_only) is not bool:
                raise ValueError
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
            observations = None

            def start_observations(profile):
                nonlocal observations
                observations = resources.enter_context(
                    PreparationObservations.for_profile(
                        profile,
                        read_cancellation=_read_cancellation,
                    )
                )
                return observations

            profile = scope._run_while_active(
                lambda: prepare_function_tool_profile(
                    home=home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    preset_id=preset_id,
                    expected_revision=expected_revision,
                    remote_catalog=remote_catalog,
                    _read_cancellation=_read_cancellation,
                    **(
                        {"_start_observations": start_observations}
                        if prepare_function_tool_profile is _PREPARE_PROFILE
                        else {}
                    ),
                )
            )
            _surface_authority_scope(surface, app_home=profile.home)
            expires = datetime.now(UTC) + timedelta(
                seconds=SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS
            )
            catalog = mounted_runtime.computer_resources
            with (
                profile_read_session(
                    profile.home, profile.agent.generation, read_cancellation=_read_cancellation
                )
                if surface.remote is None and channel_grant_review is None
                else nullcontext()
            ) as computer_read:
                presenter = _resolve_presenter_session(
                    surface,
                    preliminary=True,
                    mounted_runtime=mounted_runtime,
                    challenge_expires=expires,
                    delegation_lifetime_seconds=delegation_lifetime_seconds,
                    storage_session=computer_read,
                )
                if _read_cancellation is not None:
                    if computer_read is None:
                        raise ValueError("preparation_cancellation_reader_unavailable")
                    _read_cancellation(computer_read)
                raw = catalog.prepare_resource_for_challenge(
                    resource_reference=profile.computer_resource_reference,
                    profile_only=True,
                    durable_quarantined_physical_resource_lock_ids=(
                        durable_quarantined_computer_resource_lock_ids(
                            home=profile.home,
                            storage_provider=runtime_storage_provider(
                                profile.home, profile.agent.generation
                            ),
                            storage_session=computer_read,
                        )
                    ),
                )
                # Register cleanup before deriving policy: any later failure must
                # withdraw this exact preparation without invalidating another one.
                resources.callback(catalog.revoke_prepared_resource_for_challenge, raw)
                computer = prepare_sequential_run_computer_resource(
                    app_home=profile.home,
                    storage_provider=runtime_storage_provider(
                        profile.home, profile.agent.generation
                    ),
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
                    _storage_session=computer_read,
                )
                resources.callback(computer._revoke_initial_challenge_preparation)
            if observations is None:
                observations = start_observations(profile)
            document = profile.record.document
            memory = None
            if document.memory_mode.value == "bound":
                from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
                    _retain_published_runtime_participant,
                )

                # Recall, Observe and their model roles are constructed from the
                # same mounted generation. Enrol their exact selectors as each
                # is resolved. The native read closes before construction runs.
                participant = _retain_published_runtime_participant(
                    home=profile.home,
                    plugin_source_roots=profile.source_roots,
                    runtime_snapshot=profile.agent.generation,
                    selected_plugin_ids=(document.agent_provider_plugin_id,),
                    mounted_runtime=mounted_runtime,
                )
                with observations.host_runtime((participant,)):
                    selections = _bound_memory_selections(
                        (
                            document.memory_recall_provider_id,
                            document.memory_observe_provider_id,
                            document.memory_scope_id,
                        ),
                        app_home=profile.home,
                        source_roots=profile.source_roots,
                        runtime_snapshot=profile.agent.generation,
                        host_observations=observations,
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
                        host_observations=observations,
                    )
                resources.callback(memory.revoke)

            def checked_binding():
                from branespace.app.services.agents.tools.preparation.profile import (
                    _require_computer_source,
                )

                with observations.stage(host_only=True) as stage:
                    _require_role_context(
                        profile,
                        computer,
                        surface,
                        expires,
                        storage_session=stage.session,
                        preliminary=True,
                    )
                    if not _grant_review_only:
                        stage.profile(profile)
                        _require_computer_source(
                            profile, computer, storage_session=stage.session, preliminary=True
                        )
                    return profile._capture_review_binding(
                        computer=computer,
                        memory=memory,
                        _preliminary=True,
                        storage_session=stage.session,
                    )

            roles = PreparedFunctionToolRunRoles(
                profile,
                computer,
                scope._run_while_active(checked_binding),
                scope,
                surface,
                expires,
                get_ident(),
                memory,
                observations,
            )
        except FunctionToolProfileToolsChanged:
            raise FunctionToolRunRolesToolsChanged("profile_tools_changed") from None
        except FunctionToolProfileToolsExpired:
            raise FunctionToolRunRolesCatalogExpired("profile_catalog_expired") from None
        except Exception as error:
            if preparation_storage_failure(error) == "busy":
                raise FunctionToolRunRolesStorageBusy(_UNAVAILABLE) from None
            raise FunctionToolRunRolesUnavailable(_UNAVAILABLE) from None
        yield roles
