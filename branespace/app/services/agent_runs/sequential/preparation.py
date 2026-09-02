"""Production composition and preparation for local sequential Run surfaces.

The service admits only authority-bound ``local.cli`` or ``local.http`` and the
two ADR-123 Memory selector shapes: disabled, or one explicit correlated
Recall/Observe pair and scope. It resolves explicit provider and resource
selections from one already-mounted runtime, then feeds only exact live objects
into the ADR-123 custody chain. It does not mount, start, stop, launch, or
execute providers.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4

from branespace.app.services.agent_runs.sequential.computer_resource_profile import (
    SequentialRunComputerResourcePreparation,
    prepare_sequential_run_computer_resource,
)
from branespace.app.services.agent_runs.sequential.currentness import (
    _runtime_scope_belongs_to_mounted_runtime,
)
from branespace.app.services.agent_runs.sequential.host_custody import (
    _sequential_exact_host_loading_result,
)
from branespace.app.services.agent_runs.sequential.http_initial_challenge import (
    _prepare_local_http_sequential_run_initial_challenge,
)
from branespace.app.services.agent_runs.sequential.initial_challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeResult,
    _prepare_local_cli_sequential_run_initial_challenge,
    _present_and_initialize_local_cli_sequential_run,
)
from branespace.app.services.agent_runs.sequential.initial_currentness import (
    SequentialRunInitialCurrentnessCustody,
    _capture_sequential_run_initial_currentness_custody,
)
from branespace.app.services.agent_runs.sequential.initial_memory_owner import (
    SequentialBoundMemoryInitialOwner,
)
from branespace.app.services.agent_runs.sequential.memory_bound_preparation import (
    _bound_memory_selections,
    _prepare_sequential_bound_memory,
    _SequentialBoundMemoryPreparation,
)
from branespace.app.services.agent_runs.sequential.memory_outer_prebinding import (
    _resolve_sequential_outer_evidence,
    _SequentialOuterEvidence,
)
from branespace.app.services.agent_runs.sequential.model_callback_contracts import (
    SequentialBoundModelEffectCustody,
)
from branespace.app.services.agent_runs.sequential.native_tool_preparation import (
    PreparedSequentialNativeTool,
    prepare_sequential_native_tool,
)
from branespace.app.services.agent_runs.sequential.preparation_results import (
    LocalCliSequentialRunPreparationReason,
    LocalCliSequentialRunPreparationResult,
    LocalHttpSequentialRunPreparationResult,
    PreparedLocalCliSequentialRun,
    PreparedLocalHttpSequentialRun,
    _mint_prepared_local_cli_sequential_run,
    _mint_prepared_local_http_sequential_run,
)
from branespace.app.services.agent_runs.sequential.preparation_surface import (
    _LOCAL_CLI_SURFACE,
    _resolve_presenter_session,
    _SequentialPreparationSurface,
    _surface_authority_scope,
    _surface_result,
    _web_presenter_context,
)
from branespace.app.services.computer_executions.queries import (
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.app.services.local_access.web_shell_presenter import (
    WebShellPresenterSessionBinding,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationVectorSpaceMismatch,
)
from branespace.app.services.models.inference.bound_invocations import (
    _preseal_model_inference_child,
    _PresealedModelInferenceChild,
)
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeOperationScope,
)
from branespace.app.services.plugin_runtime.computer_mounts import (
    MountedComputerResourceCatalog,
    PreparedComputerResource,
)
from branespace.app.services.plugin_runtime.requirement_normalization import (
    AgentRunSequentialWorkerRuntimeFacet,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.plugin_settings.store import read_plugin_settings
from branespace.kernel.domain.agents.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunInitiator,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
)
from branespace.kernel.domain.agents.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_COMPUTER_PLAN_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_WORKER_SETTINGS_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
    agent_run_sequential_execution_profile_supports_native_tools,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
    SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
    SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS,
    SEQUENTIAL_RUN_COMMAND_NAME,
    SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID,
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunPrepareResult,
    build_sequential_run_prepare_result,
    generate_sequential_run_presenter_nonce,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_BINDING_SCHEMA_ID,
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.agents.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
    AgentRunSequentialWorkerSettings,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    ContextualModelInferenceRequest,
)
from branespace.kernel.domain.tools.image_generation_v2 import IMAGE_GENERATE_CAPABILITY_NAME
from branespace.kernel.domain.tools.web_search import WEB_SEARCH_CAPABILITY_NAME
from branespace.kernel.ports.secrets import SecretVault

logger = logging.getLogger(__name__)

__all__ = (
    "prepare_memory_bound_local_cli_sequential_run",
    "prepare_memory_disabled_local_cli_sequential_run",
    "present_and_initialize_memory_bound_local_cli_sequential_run",
    "present_and_initialize_memory_disabled_local_cli_sequential_run",
)

_MEMORY_DISABLED_FIELDS = (
    "memory_plugin_id",
    "memory_scope_id",
    "memory_scope_digest",
    "memory_recall_provider_id",
    "memory_recall_binding_digest",
    "memory_recall_authority_scope_digest",
    "memory_observe_provider_id",
    "memory_observe_binding_digest",
    "memory_observe_authority_scope_digest",
    "memory_recipient_id",
    "memory_downstream_flow_id",
    "memory_policy_id",
    "memory_limits_id",
    "memory_recall_dependency_id",
    "memory_observe_dependency_id",
)


class _SequentialRequestProfileFamily(StrEnum):
    GENERIC = "generic"
    CONVERSATION = "conversation"


_GENERIC_SEQUENTIAL_REQUEST_PROFILE_FAMILY = _SequentialRequestProfileFamily.GENERIC
_CONVERSATION_SEQUENTIAL_REQUEST_PROFILE_FAMILY = _SequentialRequestProfileFamily.CONVERSATION


def _request_and_execution_profile(
    request_payload: Any,
    *,
    profile_family: _SequentialRequestProfileFamily,
    native_tools_profile: bool,
    contextual_artifact_inputs: bool = False,
) -> tuple[AgentRunRequest, str]:
    if type(profile_family) is not _SequentialRequestProfileFamily:
        raise TypeError("sequential request profile family is invalid.")
    if profile_family is _SequentialRequestProfileFamily.GENERIC:
        if native_tools_profile or contextual_artifact_inputs:
            raise ValueError("native tools require a conversation sequential profile.")
        if isinstance(request_payload, Mapping) and "attachments" in request_payload:
            contextual = AgentRunContextualRequest.from_payload(request_payload)
            return (
                AgentRunRequest.from_sequential_payload(contextual.payload),
                AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
            )
        return (
            AgentRunRequest.from_payload(request_payload),
            AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        )
    if isinstance(request_payload, Mapping) and "attachments" in request_payload:
        raise ValueError("live conversation artifact bytes require Core custody.")
    request = AgentRunRequest.from_sequential_payload(request_payload)
    if not request.payload.get("metadata"):
        raise ValueError("conversation sequential request metadata is unavailable.")
    return (
        request,
        (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
            if contextual_artifact_inputs
            else AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
        ),
    )


def _request_schema_id(execution_profile: str) -> str:
    try:
        return {
            AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE: AGENT_RUN_REQUEST_SCHEMA_ID,
            AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE: (
                AGENT_RUN_SEQUENTIAL_CONTEXTUAL_REQUEST_SCHEMA_ID
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID
            ),
        }[execution_profile]
    except KeyError as exc:
        raise ValueError("sequential request execution profile is unsupported.") from exc


def _contextual_artifact_inputs(
    value: tuple[Mapping[str, Any], ...],
) -> tuple[Mapping[str, Any], ...]:
    if type(value) is not tuple:
        raise TypeError("contextual artifact custody is invalid.")
    if not value:
        return ()
    contextual = ContextualModelInferenceRequest.from_payload(
        {
            "schema_version": 1,
            "input": [
                {"type": "text", "text": "Core-owned artifact custody."},
                *value,
            ],
            "generation": {},
            "metadata": {},
        }
    )
    if len(contextual.artifact_inputs) != len(value):
        raise ValueError("contextual artifact custody is invalid.")
    return contextual.artifact_inputs


def prepare_memory_disabled_local_cli_sequential_run(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    runtime_scope: PluginRuntimeOperationScope,
    vault: SecretVault,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    resource_reference: str,
    computer_cwd: str,
    computer_predicates: Sequence[Mapping[str, Any]],
    computer_allowance: int,
    delegation_lifetime_seconds: int,
    request_payload: Any,
) -> LocalCliSequentialRunPreparationResult:
    """Prepare one exact Memory-disabled local CLI challenge.

    Every failure is collapsed to a closed result reason. Provider exceptions,
    request content, and challenge-token material never enter the result.
    """

    return _prepare_sequential_run(
        surface=_LOCAL_CLI_SURFACE,
        request_profile_family=_GENERIC_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        runtime_scope=runtime_scope,
        vault=vault,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        memory_selectors=None,
        resource_reference=resource_reference,
        computer_cwd=computer_cwd,
        computer_predicates=computer_predicates,
        computer_allowance=computer_allowance,
        delegation_lifetime_seconds=delegation_lifetime_seconds,
        request_payload=request_payload,
    )


def prepare_memory_bound_local_cli_sequential_run(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    runtime_scope: PluginRuntimeOperationScope,
    vault: SecretVault,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    memory_recall_provider_id: str,
    memory_observe_provider_id: str,
    memory_scope_id: str,
    resource_reference: str,
    computer_cwd: str,
    computer_predicates: Sequence[Mapping[str, Any]],
    computer_allowance: int,
    delegation_lifetime_seconds: int,
    request_payload: Any,
) -> LocalCliSequentialRunPreparationResult:
    """Prepare one exact correlated-Memory local CLI challenge.

    Recall provider, Observe provider, and scope are one mandatory selector
    group.  An invalid or cross-plugin pair is refused before the computer
    catalog can publish a challenge preparation.
    """

    return _prepare_sequential_run(
        surface=_LOCAL_CLI_SURFACE,
        request_profile_family=_GENERIC_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        runtime_scope=runtime_scope,
        vault=vault,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        memory_selectors=(
            memory_recall_provider_id,
            memory_observe_provider_id,
            memory_scope_id,
        ),
        resource_reference=resource_reference,
        computer_cwd=computer_cwd,
        computer_predicates=computer_predicates,
        computer_allowance=computer_allowance,
        delegation_lifetime_seconds=delegation_lifetime_seconds,
        request_payload=request_payload,
    )


def _prepare_sequential_run(
    *,
    surface: _SequentialPreparationSurface,
    request_profile_family: _SequentialRequestProfileFamily,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    runtime_scope: PluginRuntimeOperationScope,
    vault: SecretVault,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    memory_selectors: tuple[object, object, object] | None,
    resource_reference: str,
    computer_cwd: str,
    computer_predicates: Sequence[Mapping[str, Any]],
    computer_allowance: int,
    delegation_lifetime_seconds: int,
    request_payload: Any,
    contextual_artifact_inputs: tuple[Mapping[str, Any], ...] = (),
    native_tool_selectors: tuple[
        tuple[object, object, object] | None,
        tuple[object, object, object] | None,
    ]
    | None = None,
) -> LocalCliSequentialRunPreparationResult | LocalHttpSequentialRunPreparationResult:
    """Compose one exact disabled or bound local-surface preparation."""

    computer: SequentialRunComputerResourcePreparation | None = None
    computer_catalog: MountedComputerResourceCatalog | None = None
    currentness: SequentialRunInitialCurrentnessCustody | None = None
    memory: _SequentialBoundMemoryPreparation | None = None
    memory_owner: SequentialBoundMemoryInitialOwner | None = None
    raw_computer: PreparedComputerResource | None = None
    presenter_session: WebShellPresenterSessionBinding | None = None
    image_generation: PreparedSequentialNativeTool | None = None
    web_search: PreparedSequentialNativeTool | None = None
    transferred = False
    try:
        if type(surface) is not _SequentialPreparationSurface:
            raise TypeError
        exact_vault = _require_secret_vault(vault)
        app_home = resolve_home(home)
        authority_scope_name = _surface_authority_scope(surface, app_home=app_home)
        source_roots = _canonical_source_roots(plugin_source_roots)
        exact_artifact_inputs = _contextual_artifact_inputs(contextual_artifact_inputs)
        request, execution_profile = _request_and_execution_profile(
            request_payload,
            profile_family=request_profile_family,
            native_tools_profile=native_tool_selectors is not None,
            contextual_artifact_inputs=bool(exact_artifact_inputs),
        )
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or type(runtime_scope) is not PluginRuntimeOperationScope
            or not _runtime_scope_belongs_to_mounted_runtime(
                runtime_scope=runtime_scope,
                mounted_runtime=mounted_runtime,
            )
        ):
            raise ValueError
        runtime = _sequential_exact_host_loading_result(
            mounted_runtime=mounted_runtime,
            app_home=app_home,
            source_roots=source_roots,
        )
        if (
            type(runtime) is not PluginRuntimeLoadingResult
            or runtime is not mounted_runtime.loading_result
        ):
            raise ValueError
        selectors = _bound_memory_selections(
            memory_selectors,
            app_home=app_home,
            source_roots=source_roots,
            runtime_snapshot=runtime,
        )
        issued = _current_utc_second()
        challenge_expires = issued + timedelta(seconds=SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS)
        provisional_delegation_expires = issued + timedelta(seconds=delegation_lifetime_seconds)
        presenter_session = _resolve_presenter_session(
            surface,
            mounted_runtime=mounted_runtime,
            challenge_expires=challenge_expires,
            delegation_lifetime_seconds=delegation_lifetime_seconds,
        )
        worker_facet = _exact_worker_facet(
            runtime=runtime,
            agent_provider_id=agent_provider_id,
            execution_profile=execution_profile,
        )
        evidence = _resolve_sequential_outer_evidence(
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            worker_facet=worker_facet,
            model_provider_id=model_provider_id,
            model_id=model_id,
        )
        model_child = _model_child(evidence)
        worker_settings = _worker_settings(app_home=app_home, evidence=evidence)
        if native_tool_selectors is not None:
            if len(native_tool_selectors) != 2:
                raise ValueError
            image_generation = _prepare_optional_native_tool(
                selection=native_tool_selectors[0],
                capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
            )
            web_search = _prepare_optional_native_tool(
                selection=native_tool_selectors[1],
                capability_name=WEB_SEARCH_CAPABILITY_NAME,
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
            )
        if selectors is not None:
            memory = _prepare_sequential_bound_memory(
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                worker_facet=worker_facet,
                model_provider_id=model_provider_id,
                model_id=model_id,
                recall_selection=selectors[0],
                observe_selection=selectors[1],
            )

        challenge_token = SequentialRunChallengeToken.generate()
        web_presenter = _web_presenter_context(
            surface,
            presenter_session=presenter_session,
        )
        computer_catalog = mounted_runtime.computer_resources
        raw_computer = computer_catalog.prepare_resource_for_challenge(
            resource_reference=resource_reference,
            durable_quarantined_physical_resource_lock_ids=(
                durable_quarantined_computer_resource_lock_ids(home=app_home)
            ),
        )
        computer = prepare_sequential_run_computer_resource(
            app_home=app_home,
            catalog=computer_catalog,
            prepared_resource=raw_computer,
            presenter_id=surface.presenter_id,
            approval_method=surface.approval_method,
            predicate_count=len(computer_predicates),
            computer_allowance=computer_allowance,
            delegation_lifetime_seconds=delegation_lifetime_seconds,
            challenge_token=challenge_token.to_transport_value(),
            web_presenter=web_presenter,
        )
        raw_computer = None
        binding = _binding(
            evidence=evidence,
            model_child=model_child,
            computer=computer,
            worker_settings=worker_settings,
            memory_fields=(
                _memory_disabled_binding_fields() if memory is None else memory.binding_fields()
            ),
            image_generation=image_generation,
            web_search=web_search,
        )
        prepare_result, computer_plan = _prepare_result_and_computer_plan(
            binding=binding,
            evidence=evidence,
            computer=computer,
            request=request,
            computer_cwd=computer_cwd,
            computer_predicates=computer_predicates,
            computer_allowance=computer_allowance,
            delegation_lifetime_seconds=delegation_lifetime_seconds,
            challenge_token=challenge_token,
            issued=issued,
            challenge_expires=challenge_expires,
            provisional_delegation_expires=provisional_delegation_expires,
            command_origin=surface.command_origin,
            authority_scope=authority_scope_name,
            presenter_session_id=surface.presenter_session_id,
        )
        initiator = AgentRunInitiator.for_local_operator(command_origin=surface.command_origin)
        authority_scope = sequential_agent_run_authority_scope(
            initiator=initiator,
            binding=binding,
            plan_commitment=prepare_result.plan_commitment,
        )
        if memory is not None:
            memory_owner = memory.finalize_initial_owner(
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                binding=binding,
                authority_scope=authority_scope,
                prepare_result=prepare_result,
                request=request,
                command_origin=surface.command_origin,
            )
        model = SequentialBoundModelEffectCustody(
            app_home=app_home,
            plugin_source_roots=source_roots,
            child=model_child,
            artifact_inputs=exact_artifact_inputs,
            vault=exact_vault,
        )
        currentness = _capture_sequential_run_initial_currentness_custody(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            runtime_scope=runtime_scope,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            prepare_result=prepare_result,
            request=request,
            worker_settings=worker_settings,
            computer_plan=computer_plan,
            worker_recipe=worker_facet.worker_launch_recipe,
            computer=computer,
            model=model,
            image_generation=image_generation,
            web_search=web_search,
            memory_owner=memory_owner,
        )
        prepare_challenge = (
            _prepare_local_cli_sequential_run_initial_challenge
            if surface.command_origin == LOCAL_CLI_COMMAND_ORIGIN
            else _prepare_local_http_sequential_run_initial_challenge
        )
        prepared_challenge = prepare_challenge(
            app_home=app_home,
            authority_scope=authority_scope_name,
            prepare_result=prepare_result,
            binding=binding,
            computer_policy=computer.policy,
            computer_limits=computer.limits,
            live_currentness=currentness,
            now=_format_utc_second(issued),
        )
        if prepared_challenge.state is not SequentialRunInitialChallengePreparationState.PREPARED:
            return _surface_result(surface, prepared_challenge.state)
        if surface.command_origin == LOCAL_CLI_COMMAND_ORIGIN:
            prepared: PreparedLocalCliSequentialRun | PreparedLocalHttpSequentialRun = (
                _mint_prepared_local_cli_sequential_run(
                    app_home=app_home,
                    prepare_result=prepare_result,
                    prepared_challenge=prepared_challenge,
                    binding=binding,
                    computer_policy=computer.policy,
                    computer_limits=computer.limits,
                )
            )
        else:
            prepared = _mint_prepared_local_http_sequential_run(
                app_home=app_home,
                prepare_result=prepare_result,
                prepared_challenge=prepared_challenge,
                binding=binding,
                computer_policy=computer.policy,
                computer_limits=computer.limits,
                presenter_registry=surface.presenter_registry,
                presenter_session=presenter_session,
                shell_origin=surface.shell_origin,
            )
        transferred = True
        return _surface_result(
            surface,
            SequentialRunInitialChallengePreparationState.PREPARED,
            prepared=prepared,
        )
    except _MemoryActiveGenerationVectorSpaceMismatch:
        logger.warning(
            "Sequential Run preparation stopped because the active Memory generation "
            "does not match the current embedding vector space."
        )
        return _surface_result(
            surface,
            SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            reason=(
                LocalCliSequentialRunPreparationReason.MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH
            ),
        )
    except Exception:
        logger.exception("Sequential Run preparation failed before challenge publication.")
        return _surface_result(
            surface,
            SequentialRunInitialChallengePreparationState.UNAVAILABLE,
        )
    finally:
        if not transferred:
            _revoke_untransferred(
                currentness=currentness,
                computer=computer,
                computer_catalog=computer_catalog,
                raw_computer=raw_computer,
            )
            if currentness is None and memory_owner is not None:
                with suppress(BaseException):
                    memory_owner.revoke()
            if memory is not None:
                memory.revoke()


def present_and_initialize_memory_disabled_local_cli_sequential_run(
    *,
    prepared: PreparedLocalCliSequentialRun,
) -> SequentialRunInitialChallengeResult:
    """Consume one exact prepared owner through the existing CLI ceremony."""

    return _present_and_initialize_prepared_local_cli_sequential_run(
        prepared,
        expected_memory_mode="disabled",
    )


def present_and_initialize_memory_bound_local_cli_sequential_run(
    *,
    prepared: PreparedLocalCliSequentialRun,
) -> SequentialRunInitialChallengeResult:
    """Consume one exact correlated-Memory owner through the CLI ceremony."""

    return _present_and_initialize_prepared_local_cli_sequential_run(
        prepared,
        expected_memory_mode="bound",
    )


def _present_and_initialize_prepared_local_cli_sequential_run(
    prepared: PreparedLocalCliSequentialRun,
    *,
    expected_memory_mode: str,
) -> SequentialRunInitialChallengeResult:
    """Consume one exact mode-sealed local CLI preparation."""

    if (
        type(prepared) is not PreparedLocalCliSequentialRun
        or prepared.prepare_result.plan.payload["memory_mode"] != expected_memory_mode
    ):
        raise TypeError("prepared local CLI sequential Run is unavailable.")
    app_home, challenge, binding, policy, limits = prepared._claim_for_presentation()
    return _present_and_initialize_local_cli_sequential_run(
        app_home=app_home,
        prepared=challenge,
        binding=binding,
        computer_policy=policy,
        computer_limits=limits,
    )


def _exact_worker_facet(
    *,
    runtime: PluginRuntimeLoadingResult,
    agent_provider_id: str,
    execution_profile: str,
) -> AgentRunSequentialWorkerRuntimeFacet:
    matches = tuple(
        facet
        for facet in runtime.agent_run_sequential_worker_facets
        if facet.provider_id == agent_provider_id
        and facet.runtime_requirement.execution_profile == execution_profile
    )
    if len(matches) != 1 or type(matches[0]) is not AgentRunSequentialWorkerRuntimeFacet:
        raise ValueError
    return matches[0]


def _model_child(evidence: _SequentialOuterEvidence) -> _PresealedModelInferenceChild:
    model = evidence.model
    authority_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=model.provider_snapshot.provider_id,
        provider_plugin_id=model.provider_snapshot.provider_plugin_id,
        provider_class=model.authority_snapshot.provider_class,
        model_id=model.model_id,
        data_egress_class=model.authority_snapshot.data_egress_class,
        connection_type_id=model.authority_snapshot.connection_type_id,
    )
    return _preseal_model_inference_child(
        caller_activation=evidence.agent.activation,
        provider=model.provider,
        provider_activation=model.activation,
        provider_contract=model.contract_sidecar,
        authority_scope=authority_scope,
        loading_result=evidence.loading_result,
    )


def _worker_settings(
    *,
    app_home: Path,
    evidence: _SequentialOuterEvidence,
) -> AgentRunSequentialWorkerSettings:
    agent = evidence.agent
    plugin_id = agent.provider_snapshot.provider_plugin_id
    manifest_digest = agent.activation_snapshot.manifest_digest
    snapshot = read_plugin_settings(database_path(app_home), plugin_id=plugin_id)
    if snapshot is None:
        revision = None
        settings: Mapping[str, Any] = {}
    else:
        if (
            snapshot.plugin_id != plugin_id
            or snapshot.plugin_version != agent.plugin_version
            or snapshot.manifest_digest != manifest_digest
        ):
            raise ValueError
        revision = snapshot.revision
        settings = snapshot.settings
    return AgentRunSequentialWorkerSettings(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_WORKER_SETTINGS_SCHEMA_ID,
            "schema_version": 1,
            "plugin_id": plugin_id,
            "plugin_version": agent.plugin_version,
            "manifest_digest": manifest_digest,
            "revision": revision,
            "settings": settings,
        }
    )


def _memory_disabled_binding_fields() -> Mapping[str, Any]:
    return {
        "memory_mode": "disabled",
        **{field_name: None for field_name in _MEMORY_DISABLED_FIELDS},
    }


def _prepare_optional_native_tool(
    *,
    selection: tuple[object, object, object] | None,
    capability_name: str,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
) -> PreparedSequentialNativeTool | None:
    if selection is None:
        return None
    if type(selection) is not tuple or len(selection) != 3:
        raise ValueError
    provider_id, provider_plugin_id, model_id = selection
    if not all(type(value) is str for value in selection):
        raise ValueError
    prepared = prepare_sequential_native_tool(
        home=app_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        capability_name=capability_name,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        model_id=model_id,
    )
    if prepared is None:
        raise ValueError
    return prepared


def _binding(
    *,
    evidence: _SequentialOuterEvidence,
    model_child: _PresealedModelInferenceChild,
    computer: SequentialRunComputerResourcePreparation,
    worker_settings: AgentRunSequentialWorkerSettings,
    memory_fields: Mapping[str, Any],
    image_generation: PreparedSequentialNativeTool | None,
    web_search: PreparedSequentialNativeTool | None,
) -> SequentialAgentRunBinding:
    if set(memory_fields) != {"memory_mode", *_MEMORY_DISABLED_FIELDS}:
        raise ValueError
    agent = evidence.agent
    model = evidence.model
    agent_sidecar = agent.contract_sidecar_snapshot
    model_sidecar = model.contract_sidecar_snapshot
    model_activation = model.activation_snapshot
    tool_profile = agent_run_sequential_execution_profile_supports_native_tools(
        agent.runtime_requirement_snapshot.execution_profile
    )
    if not tool_profile and (image_generation is not None or web_search is not None):
        raise ValueError
    payload = {
        "schema_id": SEQUENTIAL_AGENT_RUN_BINDING_SCHEMA_ID,
        "schema_version": 1,
        "execution_profile": agent.runtime_requirement_snapshot.execution_profile,
        "capability_name": "agent.run",
        "host_generation_id": computer.binding["host_generation_id"],
        "agent_provider_id": agent.provider_snapshot.provider_id,
        "agent_provider_plugin_id": agent.provider_snapshot.provider_plugin_id,
        "agent_manifest_digest": agent.activation_snapshot.manifest_digest,
        "agent_runtime_artifact_revision": (agent.activation_snapshot.runtime_artifact_revision),
        "agent_contract_steward_plugin_id": agent_sidecar.steward_plugin_id,
        "agent_contract_id": agent_sidecar.contract_id,
        "agent_contract_digest": agent_sidecar.contract_digest,
        "agent_runtime_sidecar_steward_plugin_id": agent_sidecar.steward_plugin_id,
        "agent_runtime_sidecar_contract_id": agent_sidecar.contract_id,
        "agent_runtime_sidecar_contract_digest": agent_sidecar.contract_digest,
        "agent_worker_handler_facet_id": AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
        "agent_settings_revision": worker_settings.payload["revision"],
        "model_provider_id": model.provider_snapshot.provider_id,
        "model_provider_plugin_id": model.provider_snapshot.provider_plugin_id,
        "model_id": model.model_id,
        "model_manifest_digest": model_activation.manifest_digest,
        "model_runtime_artifact_revision": model_activation.runtime_artifact_revision,
        "model_contract_steward_plugin_id": model_sidecar.steward_plugin_id,
        "model_contract_id": model_sidecar.contract_id,
        "model_contract_digest": model_sidecar.contract_digest,
        "model_runtime_sidecar_steward_plugin_id": model_sidecar.steward_plugin_id,
        "model_runtime_sidecar_contract_id": model_sidecar.contract_id,
        "model_runtime_sidecar_contract_digest": model_sidecar.contract_digest,
        "model_authority_scope_schema_id": model_child.authority_scope.schema_id,
        "model_authority_scope_digest": model_child.authority_scope.digest,
        **memory_fields,
        "computer_binding": dict(computer.binding),
        "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
        "runtime_requirement_digest": agent.runtime_requirement_snapshot.digest,
    }
    if tool_profile:
        payload.update(
            {
                "image_generation_binding": (
                    None if image_generation is None else image_generation.binding.payload
                ),
                "web_search_binding": None if web_search is None else web_search.binding.payload,
            }
        )
    return SequentialAgentRunBinding(payload)


def _prepare_result_and_computer_plan(
    *,
    binding: SequentialAgentRunBinding,
    evidence: _SequentialOuterEvidence,
    computer: SequentialRunComputerResourcePreparation,
    request: AgentRunRequest,
    computer_cwd: str,
    computer_predicates: Sequence[Mapping[str, Any]],
    computer_allowance: int,
    delegation_lifetime_seconds: int,
    challenge_token: SequentialRunChallengeToken,
    issued: datetime,
    challenge_expires: datetime,
    provisional_delegation_expires: datetime,
    command_origin: str,
    authority_scope: str,
    presenter_session_id: str | None,
) -> tuple[SequentialRunPrepareResult, AgentRunSequentialComputerPlan]:
    memory_mode = binding.payload["memory_mode"]
    descriptor = computer._prepared_resource_for_currentness().mounted_resource.descriptor
    tool_profile = agent_run_sequential_execution_profile_supports_native_tools(
        binding.payload["execution_profile"]
    )
    prepare_request_payload = {
        "schema_id": (
            SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID
            if tool_profile
            else SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID
        ),
        "schema_version": 1,
        "agent_provider_id": binding.payload["agent_provider_id"],
        "model_provider_id": binding.payload["model_provider_id"],
        "model_id": binding.payload["model_id"],
        "presenter_session_id": presenter_session_id,
        "memory_mode": memory_mode,
        "memory_recall_provider_id": binding.payload["memory_recall_provider_id"],
        "memory_observe_provider_id": binding.payload["memory_observe_provider_id"],
        "memory_scope_id": binding.payload["memory_scope_id"],
        "resource_reference": binding.computer_binding["resource_reference"],
        "computer_cwd": computer_cwd,
        "computer_predicates": list(computer_predicates),
        "computer_allowance": computer_allowance,
        "delegation_lifetime_seconds": delegation_lifetime_seconds,
        "request": request.payload,
    }
    if tool_profile:
        for prefix in ("image_generation", "web_search"):
            tool_binding = binding.payload[f"{prefix}_binding"]
            prepare_request_payload.update(
                {
                    f"{prefix}_provider_id": (
                        None if tool_binding is None else tool_binding["provider_id"]
                    ),
                    f"{prefix}_provider_plugin_id": (
                        None if tool_binding is None else tool_binding["provider_plugin_id"]
                    ),
                    f"{prefix}_model_id": (
                        None if tool_binding is None else tool_binding["model_id"]
                    ),
                }
            )
    prepare_request = SequentialRunPrepareRequest(prepare_request_payload)
    packet = new_sequential_run_challenge_packet(
        challenge_id=str(uuid4()),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=prepare_request,
        challenge_token=challenge_token,
    )
    plan = SequentialRunDisplayedPlan(
        {
            "schema_id": SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
            "schema_version": 1,
            "execution_profile": binding.payload["execution_profile"],
            "challenge_id": packet.challenge_id,
            "invocation_id": str(uuid4()),
            "host_generation_id": binding.payload["host_generation_id"],
            "command_name": SEQUENTIAL_RUN_COMMAND_NAME,
            "command_origin": command_origin,
            "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
            "authority_scope": authority_scope,
            "presenter_id": computer.policy.payload["presenter_id"],
            "approval_method": computer.policy.payload["approval_method"],
            "warning_id": computer.policy.payload["warning_id"],
            "presenter_nonce": generate_sequential_run_presenter_nonce(),
            "presenter_session_id": presenter_session_id,
            "agent_worker_trust_class": SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
            "agent_worker_containment": SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
            "agent_provider_id": binding.payload["agent_provider_id"],
            "agent_provider_plugin_id": binding.payload["agent_provider_plugin_id"],
            "agent_runtime_artifact_revision": binding.payload["agent_runtime_artifact_revision"],
            "model_provider_id": binding.payload["model_provider_id"],
            "model_provider_plugin_id": binding.payload["model_provider_plugin_id"],
            "model_id": binding.payload["model_id"],
            "model_provider_class": evidence.model.authority_snapshot.provider_class,
            "model_data_egress_class": evidence.model.authority_snapshot.data_egress_class,
            "memory_mode": memory_mode,
            "memory_plugin_id": binding.payload["memory_plugin_id"],
            "memory_recall_provider_id": binding.payload["memory_recall_provider_id"],
            "memory_observe_provider_id": binding.payload["memory_observe_provider_id"],
            "memory_scope_id": binding.payload["memory_scope_id"],
            "resource_reference": binding.computer_binding["resource_reference"],
            "resource_descriptor_digest": binding.computer_binding["resource_descriptor_digest"],
            "principal_class": binding.computer_binding["principal_class"],
            "computer_cwd": prepare_request.payload["computer_cwd"],
            "computer_predicates": prepare_request.payload["computer_predicates"],
            "computer_allowance": prepare_request.payload["computer_allowance"],
            "delegation_lifetime_seconds": prepare_request.payload["delegation_lifetime_seconds"],
            "concurrency": 1,
            "agent_binding_digest": binding.digest,
            "computer_binding_digest": binding.computer_binding_digest,
            "policy_digest": computer.policy.digest,
            "limits_digest": computer.limits.digest,
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "issued_at": _format_utc_second(issued),
            "challenge_expires_at": _format_utc_second(challenge_expires),
            "request_schema_id": _request_schema_id(binding.payload["execution_profile"]),
            "request": request.payload,
        }
    )
    computer_plan = AgentRunSequentialComputerPlan(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_COMPUTER_PLAN_SCHEMA_ID,
            "schema_version": 1,
            "role_alias": "computer",
            "safe_resource_descriptor": descriptor.payload,
            "approved_cwd": prepare_request.payload["computer_cwd"],
            "approved_predicates": prepare_request.payload["computer_predicates"],
            "allowance_total": prepare_request.payload["computer_allowance"],
            "delegation_expires_at": _format_utc_second(provisional_delegation_expires),
            "principal_class": binding.computer_binding["principal_class"],
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "mediated_callbacks_only": True,
            "agent_worker_containment": SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
        }
    )
    return build_sequential_run_prepare_result(packet, plan), computer_plan


def _canonical_source_roots(value: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(value, str | bytes | Path):
        raise ValueError
    roots = tuple(Path(root).expanduser().resolve() for root in value)
    if not roots or len(roots) != len(set(roots)) or any(not root.is_dir() for root in roots):
        raise ValueError
    return roots


def _require_secret_vault(value: object) -> SecretVault:
    """Validate the caller-owned vault shape without invoking or replacing it."""

    required_methods = (
        "has_secret",
        "read_secret",
        "store_secret",
        "update_secret",
        "delete_secret",
    )
    if any(not callable(getattr(value, method_name, None)) for method_name in required_methods):
        raise TypeError("sequential Run secret vault is unavailable.")
    return value


def _current_utc_second() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _format_utc_second(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _revoke_untransferred(
    *,
    currentness: SequentialRunInitialCurrentnessCustody | None,
    computer: SequentialRunComputerResourcePreparation | None,
    computer_catalog: MountedComputerResourceCatalog | None,
    raw_computer: PreparedComputerResource | None,
) -> None:
    if currentness is not None:
        with suppress(BaseException):
            currentness.revoke_memory_owner()
        return
    if computer is not None:
        with suppress(BaseException):
            computer._revoke_initial_challenge_preparation()
        return
    if computer_catalog is not None and raw_computer is not None:
        with suppress(BaseException):
            computer_catalog.revoke_prepared_resource_for_challenge(raw_computer)
