"""Transport-neutral preparation owner for one selected ADR-125 v2 Run.

This module stops immediately before durable challenge preparation.  It owns
the exact v2 packet, token, ordinary ADR-123 composition, construction
preflight, and optional bound-Memory custody until one exact local surface
claims them for its challenge owner.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from contextlib import suppress
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
    prepare_sequential_run_computer_resource,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialBoundModelEffectCustody,
)
from branespace.app.services.agents.runs.sequential.construction.initial.currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
    _capture_sequential_run_response_construction_initial_currentness_custody,
)
from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
    SequentialResponseConstructionBoundMemoryInitialOwner,
)
from branespace.app.services.agents.runs.sequential.construction.memory.preparation_handoff import (
    _open_response_construction_memory_preparation_handoff,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
    _runtime_scope_belongs_to_mounted_runtime,
)
from branespace.app.services.agents.runs.sequential.execution.host.custody import (
    _sequential_exact_host_loading_result,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation import (
    _bound_memory_selections,
    _prepare_sequential_bound_memory,
    _SequentialBoundMemoryPreparation,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.plan import (
    _binding,
    _format_utc_second,
    _memory_disabled_binding_fields,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.preparation import (
    _canonical_source_roots,
    _current_utc_second,
    _exact_worker_facet,
    _model_child,
    _require_secret_vault,
    _worker_settings,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _LOCAL_CLI_SURFACE,
    _resolve_presenter_session,
    _SequentialPreparationSurface,
    _surface_authority_scope,
    _web_presenter_context,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.direct.queries import (
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeOperationScope,
)
from branespace.app.services.extensions.runtime.computer.computer_challenge_preparation_handoff import (
    _open_prepared_computer_resource_challenge_handoff,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MountedComputerResourceCatalog,
    PreparedComputerResource,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AgentRunSequentialResponseConstructionSelection,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plan_validation import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionDisplayedPlan,
    SequentialRunResponseConstructionPrepareRequest,
    SequentialRunResponseConstructionPrepareResult,
    build_sequential_run_response_construction_prepare_result,
    new_sequential_run_response_construction_challenge_packet,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunInitiator,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
    SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
    SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS,
    SEQUENTIAL_RUN_COMMAND_NAME,
    SequentialRunChallengeToken,
    generate_sequential_run_presenter_nonce,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_COMPUTER_PLAN_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.computer_delegation_policy import (
    computer_delegation_deadline,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

from .attempt import (
    _adopt_computer_preparation_handoff,
    _adopt_memory_initial_owner_handoff,
    _adopt_memory_preparation_handoff,
    _bind_preparation_attempt,
    _publish_preparation_failure_cleanup,
    _publish_prepared_composition,
    _retain_computer_preparation,
    _retain_computer_preparation_handoff,
    _retain_currentness,
    _retain_memory_owner,
    _retain_memory_preparation,
    _retain_memory_preparation_handoff,
    _retain_raw_computer_preparation,
    _SequentialResponseConstructionPreparationAttemptOwner,
)
from .owner import (
    _CLEANUP_REQUIRED_PREPARATION_RESULT,
    _PREPARED_PREPARATION_RESULT,
    _UNAVAILABLE_PREPARATION_RESULT,
    SequentialRunResponseConstructionPreparationResult,
    _mint_prepared_sequential_run_response_construction_composition,
)
from .owner import (
    PreparedSequentialRunResponseConstructionComposition as PreparedSequentialRunResponseConstructionComposition,
)
from .owner import (
    SequentialRunResponseConstructionPreparationState as SequentialRunResponseConstructionPreparationState,
)
from .preflight import (
    _resolve_sequential_response_construction_preflight,
    _SequentialResponseConstructionPreflightEvidence,
)

__all__: tuple[str, ...] = ()


def _prepare_sequential_run_response_construction(
    *,
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    surface: _SequentialPreparationSurface,
    selection: AgentRunSequentialResponseConstructionSelection,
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
) -> SequentialRunResponseConstructionPreparationResult:
    """Compose selected v2 custody without persisting or presenting a challenge."""

    computer: SequentialRunComputerResourcePreparation | None = None
    computer_catalog: MountedComputerResourceCatalog | None = None
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody | None = None
    memory: _SequentialBoundMemoryPreparation | None = None
    memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None = None
    prepared: PreparedSequentialRunResponseConstructionComposition | None = None
    raw_computer: PreparedComputerResource | None = None
    try:
        if not _bind_preparation_attempt(attempt, surface=surface):
            raise ValueError
        exact_surface = _require_exact_surface(surface)
        exact_selection = _require_exact_selection(selection)
        exact_vault = _require_secret_vault(vault)
        app_home = resolve_home(home)
        _surface_authority_scope(exact_surface, app_home=app_home)
        source_roots = _canonical_source_roots(plugin_source_roots)
        request = AgentRunRequest.from_payload(request_payload)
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

        # ADR-125 requires this content-free route resolution before token or
        # durable challenge material can exist.
        source_records = discover_source_plugins(source_roots).records
        preflight = _resolve_sequential_response_construction_preflight(
            selection=exact_selection,
            command_origin=exact_surface.command_origin,
            source_records=source_records,
            mounted_runtime=mounted_runtime,
            runtime_snapshot=runtime,
            app_home=app_home,
            source_roots=source_roots,
        )
        selectors = _bound_memory_selections(
            memory_selectors,
            app_home=app_home,
            source_roots=source_roots,
            runtime_snapshot=runtime,
        )
        issued = _current_utc_second()
        challenge_expires = issued + timedelta(seconds=SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS)
        provisional_delegation_expires = computer_delegation_deadline(
            issued, delegation_lifetime_seconds
        )
        presenter_session = _resolve_presenter_session(
            exact_surface,
            mounted_runtime=mounted_runtime,
            challenge_expires=challenge_expires,
            delegation_lifetime_seconds=delegation_lifetime_seconds,
        )
        worker_facet = _exact_worker_facet(
            runtime=runtime,
            agent_provider_id=agent_provider_id,
            execution_profile=AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        )
        from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
            _resolve_sequential_outer_evidence,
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
        if selectors is not None:
            memory_handoff = _open_response_construction_memory_preparation_handoff()
            _retain_memory_preparation_handoff(attempt, memory_handoff)
            _prepare_sequential_bound_memory(
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                worker_facet=worker_facet,
                model_provider_id=model_provider_id,
                model_id=model_id,
                recall_selection=selectors[0],
                observe_selection=selectors[1],
                _publication_handoff=memory_handoff,
            )
            memory = _adopt_memory_preparation_handoff(attempt, memory_handoff)
            if memory is None:
                raise RuntimeError

        challenge_token = SequentialRunChallengeToken.generate()
        computer_catalog = mounted_runtime.computer_resources
        computer_handoff = _open_prepared_computer_resource_challenge_handoff()
        _retain_computer_preparation_handoff(attempt, computer_handoff)
        computer_catalog._prepare_resource_for_challenge_into_response_construction_handoff(
            resource_reference=resource_reference,
            durable_quarantined_physical_resource_lock_ids=(
                durable_quarantined_computer_resource_lock_ids(
                    home=app_home, storage_provider=runtime_storage_provider(app_home, runtime)
                )
            ),
            handoff=computer_handoff,
        )
        raw_computer = _adopt_computer_preparation_handoff(
            attempt,
            computer_handoff,
            catalog=computer_catalog,
        )
        if raw_computer is None:
            raise RuntimeError
        computer = prepare_sequential_run_computer_resource(
            app_home=app_home,
            storage_provider=runtime_storage_provider(app_home, runtime),
            catalog=computer_catalog,
            prepared_resource=raw_computer,
            presenter_id=exact_surface.presenter_id,
            approval_method=exact_surface.approval_method,
            predicate_count=len(computer_predicates),
            computer_allowance=computer_allowance,
            delegation_lifetime_seconds=delegation_lifetime_seconds,
            challenge_token=challenge_token.to_transport_value(),
            web_presenter=_web_presenter_context(
                exact_surface,
                presenter_session=presenter_session,
            ),
        )
        _retain_computer_preparation(attempt, computer)
        raw_computer = None
        binding = _binding(
            evidence=evidence,
            model_child=model_child,
            computer=computer,
            worker_settings=worker_settings,
            memory_fields=(
                _memory_disabled_binding_fields() if memory is None else memory.binding_fields()
            ),
            image_generation=None,
            web_search=None,
        )
        prepare_result, computer_plan = _prepare_result_and_computer_plan(
            selection=exact_selection,
            preflight=preflight,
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
            surface=exact_surface,
        )
        _require_coherent_computer_plan(
            binding=binding,
            computer=computer,
            computer_plan=computer_plan,
            prepare_result=prepare_result,
            delegation_expires_at=_format_utc_second(provisional_delegation_expires),
        )
        initiator = AgentRunInitiator.for_local_operator(
            command_origin=exact_surface.command_origin
        )
        authority_scope = sequential_agent_run_authority_scope(
            initiator=initiator,
            binding=binding,
            plan_commitment=prepare_result.plan_commitment,
        )
        if memory is not None:
            memory.finalize_response_construction_initial_owner(
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                binding=binding,
                authority_scope=authority_scope,
                prepare_result=prepare_result,
                request=request,
                command_origin=exact_surface.command_origin,
                _publication_handoff=memory_handoff,
            )
            memory_owner = _adopt_memory_initial_owner_handoff(
                attempt,
                memory_handoff,
            )
            if memory_owner is None:
                raise RuntimeError
        model = SequentialBoundModelEffectCustody(
            app_home=app_home,
            plugin_source_roots=source_roots,
            child=model_child,
            vault=exact_vault,
        )
        currentness = _capture_sequential_run_response_construction_initial_currentness_custody(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            runtime_scope=runtime_scope,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            prepare_result=prepare_result,
            preflight=preflight,
            request=request,
            worker_settings=worker_settings,
            computer_plan=computer_plan,
            worker_recipe=worker_facet.worker_launch_recipe,
            computer=computer,
            model=model,
        )
        _retain_currentness(attempt, currentness)
        prepared = _mint_prepared_sequential_run_response_construction_composition(
            app_home=app_home,
            surface=exact_surface,
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=authority_scope,
            computer_policy=computer.policy,
            computer_limits=computer.limits,
            currentness=currentness,
            memory_owner=memory_owner,
            issued_at=_format_utc_second(issued),
        )
        if not _publish_prepared_composition(attempt, prepared=prepared):
            raise RuntimeError
        return _PREPARED_PREPARATION_RESULT
    except BaseException:
        _retain_failed_preparation_locals(
            attempt,
            memory=memory,
            computer_catalog=computer_catalog,
            raw_computer=raw_computer,
            computer=computer,
            memory_owner=memory_owner,
            currentness=currentness,
            prepared=prepared,
        )
        if getattr(attempt, "_state", None) in {"prepared", "prepared_claimed"}:
            return _PREPARED_PREPARATION_RESULT
        if _publish_preparation_failure_cleanup(attempt):
            return _CLEANUP_REQUIRED_PREPARATION_RESULT
        return _UNAVAILABLE_PREPARATION_RESULT


def _retain_failed_preparation_locals(
    attempt: object,
    *,
    memory: object,
    computer_catalog: object,
    raw_computer: object,
    computer: object,
    memory_owner: object,
    currentness: object,
    prepared: object,
) -> None:
    if type(attempt) is not _SequentialResponseConstructionPreparationAttemptOwner:
        return
    if type(memory) is _SequentialBoundMemoryPreparation:
        with suppress(BaseException):
            _retain_memory_preparation(attempt, memory)
    if (
        type(computer_catalog) is MountedComputerResourceCatalog
        and type(raw_computer) is PreparedComputerResource
    ):
        with suppress(BaseException):
            _retain_raw_computer_preparation(
                attempt,
                catalog=computer_catalog,
                raw=raw_computer,
            )
    if type(computer) is SequentialRunComputerResourcePreparation:
        with suppress(BaseException):
            _retain_computer_preparation(attempt, computer)
    if type(memory_owner) is SequentialResponseConstructionBoundMemoryInitialOwner:
        with suppress(BaseException):
            _retain_memory_owner(attempt, memory_owner)
    if type(currentness) is SequentialRunResponseConstructionInitialCurrentnessCustody:
        with suppress(BaseException):
            _retain_currentness(attempt, currentness)
    if type(prepared) is PreparedSequentialRunResponseConstructionComposition:
        with suppress(BaseException):
            _publish_prepared_composition(attempt, prepared=prepared)


def _prepare_result_and_computer_plan(
    *,
    selection: AgentRunSequentialResponseConstructionSelection,
    preflight: _SequentialResponseConstructionPreflightEvidence,
    binding: SequentialAgentRunBinding,
    evidence: Any,
    computer: SequentialRunComputerResourcePreparation,
    request: AgentRunRequest,
    computer_cwd: str,
    computer_predicates: Sequence[Mapping[str, Any]],
    computer_allowance: int,
    delegation_lifetime_seconds: int,
    challenge_token: SequentialRunChallengeToken,
    issued: Any,
    challenge_expires: Any,
    provisional_delegation_expires: Any,
    surface: _SequentialPreparationSurface,
) -> tuple[
    SequentialRunResponseConstructionPrepareResult,
    AgentRunSequentialComputerPlan,
]:
    memory_mode = binding.payload["memory_mode"]
    descriptor = computer._prepared_resource_for_currentness().mounted_resource.descriptor
    prepare_request = SequentialRunResponseConstructionPrepareRequest(
        {
            "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
            "schema_version": 2,
            "agent_provider_id": binding.payload["agent_provider_id"],
            "model_provider_id": binding.payload["model_provider_id"],
            "model_id": binding.payload["model_id"],
            "presenter_session_id": surface.presenter_session_id,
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
            "response_construction_selection": selection.payload,
        }
    )
    packet = new_sequential_run_response_construction_challenge_packet(
        challenge_id=str(uuid4()),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=prepare_request,
        challenge_token=challenge_token,
    )
    plan = SequentialRunResponseConstructionDisplayedPlan(
        {
            "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
            "schema_version": 2,
            "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
            "challenge_id": packet.challenge_id,
            "invocation_id": str(uuid4()),
            "host_generation_id": binding.payload["host_generation_id"],
            "command_name": SEQUENTIAL_RUN_COMMAND_NAME,
            "command_origin": surface.command_origin,
            "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
            "authority_scope": _surface_authority_scope(
                surface,
                app_home=preflight._runtime_fence.app_home,
            ),
            "presenter_id": computer.policy.payload["presenter_id"],
            "approval_method": computer.policy.payload["approval_method"],
            "warning_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
            "presenter_nonce": generate_sequential_run_presenter_nonce(),
            "presenter_session_id": surface.presenter_session_id,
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
            "request_schema_id": AGENT_RUN_REQUEST_SCHEMA_ID,
            "request": request.payload,
            "response_construction": preflight.display.payload,
            "response_construction_display_digest": preflight.display_digest,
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
    return build_sequential_run_response_construction_prepare_result(packet, plan), computer_plan


def _require_exact_surface(
    surface: _SequentialPreparationSurface,
) -> _SequentialPreparationSurface:
    if type(surface) is not _SequentialPreparationSurface:
        raise TypeError
    if surface.command_origin == LOCAL_CLI_COMMAND_ORIGIN:
        if surface is not _LOCAL_CLI_SURFACE:
            raise ValueError
        return surface
    if surface.command_origin != LOCAL_HTTP_COMMAND_ORIGIN:
        raise ValueError
    presenter_pair = (surface.presenter_id, surface.approval_method)
    if surface.presenter_session_id is None:
        if (
            presenter_pair
            != (
                SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
                SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
            )
            or surface.shell_origin is not None
            or surface.presenter_registry is not None
        ):
            raise ValueError
    elif (
        presenter_pair
        != (
            SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
            SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
        )
        or type(surface.shell_origin) is not str
        or type(surface.presenter_registry) is not InMemoryWebShellPresenterRegistry
    ):
        raise ValueError
    return surface


def _require_coherent_computer_plan(
    *,
    binding: SequentialAgentRunBinding,
    computer: SequentialRunComputerResourcePreparation,
    computer_plan: AgentRunSequentialComputerPlan,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    delegation_expires_at: str,
) -> None:
    descriptor = computer.safe_resource_descriptor
    bound = binding.computer_binding
    displayed = prepare_result.plan.payload
    worker = computer_plan.payload
    if (
        computer.binding != bound
        or computer.policy.digest != bound["policy_digest"]
        or computer.limits.digest != bound["limits_digest"]
        or worker["safe_resource_descriptor"] != descriptor
        or worker["delegation_expires_at"] != delegation_expires_at
        or descriptor["resource_reference"] != bound["resource_reference"]
        or descriptor["descriptor_digest"] != bound["resource_descriptor_digest"]
        or displayed["computer_binding_digest"] != binding.computer_binding_digest
        or displayed["resource_reference"] != descriptor["resource_reference"]
        or displayed["resource_descriptor_digest"] != descriptor["descriptor_digest"]
        or displayed["policy_digest"] != computer.policy.digest
        or displayed["limits_digest"] != computer.limits.digest
    ):
        raise ValueError


def _require_exact_selection(
    selection: AgentRunSequentialResponseConstructionSelection,
) -> AgentRunSequentialResponseConstructionSelection:
    if type(selection) is not AgentRunSequentialResponseConstructionSelection:
        raise TypeError
    exact = AgentRunSequentialResponseConstructionSelection(selection.payload)
    if exact.payload != selection.payload:
        raise ValueError
    return exact
