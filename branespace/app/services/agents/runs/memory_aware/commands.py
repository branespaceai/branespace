from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.core.dtos import (
    AgentRunInvocationResult,
    MemoryAwareAgentRunInvocationResult,
    MemoryAwareAgentRunLaneResult,
)
from branespace.app.services.agents.runs.core.invocation import (
    ADMISSION_DENIED_REASON,
    AGENT_RUN_COMMAND_POLICY,
    AGENT_RUN_DIRECT_COMMAND_POLICY,
    COMMAND_DENIED_REASON,
    NOT_ROUTED_REASON,
    PAYLOAD_INVALID_REASON,
    invocation_result,
)
from branespace.app.services.agents.runs.memory_aware.coordinator import (
    _coordinate_agent_run_memory_aware_execution,
)
from branespace.app.services.agents.runs.memory_aware.dtos import (
    MemoryAwareAgentRunProfilePlan,
)
from branespace.app.services.agents.runs.memory_aware.execution import (
    _AgentRunMemoryAwareExecutionAuthorityDenied,
    _prepare_agent_run_memory_aware_execution,
)
from branespace.app.services.agents.runs.memory_aware.profile_preparation import (
    _prepare_agent_run_memory_aware_profile,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunInitiator,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_INVOKE_COMMAND,
    AgentRunContractValidationError,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDecision,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.kernel.ports.substrate.secrets import SecretVault


@dataclass(frozen=True, repr=False, slots=True)
class _MemoryAwareAgentRunResultMetadata:
    execution_profile: str
    agent_provider_plugin_id: str
    model_provider_plugin_id: str
    binding_schema_id: str
    binding_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    model_authority_scope_schema_id: str
    model_authority_scope_digest: str
    runtime_requirement_digest: str
    memory_recall_lanes: tuple[MemoryAwareAgentRunLaneResult, ...]
    memory_observe_lanes: tuple[MemoryAwareAgentRunLaneResult, ...]


def invoke_memory_aware_agent_run_from_local_operator(
    *,
    home: Path | None,
    request_payload: Any,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    mounted_runtime: MountedPluginRuntime,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path],
    vault: SecretVault | None = None,
    agent_run_invocation_id: str | None = None,
    native_stats_repository: NativeStatsRepository | None = None,
) -> AgentRunInvocationResult | MemoryAwareAgentRunInvocationResult:
    return _invoke_memory_aware_agent_run(
        native_stats_repository=native_stats_repository,
        home=home,
        request_payload=request_payload,
        profile_plan=profile_plan,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        mounted_runtime=mounted_runtime,
        command_origin=command_origin,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        agent_run_invocation_id=agent_run_invocation_id,
        direct_http_authorized=False,
    )


def _invoke_memory_aware_agent_run_from_local_http_with_id(
    *,
    home: Path | None,
    request_payload: Any,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    mounted_runtime: MountedPluginRuntime,
    plugin_source_roots: Iterable[Path],
    vault: SecretVault | None,
    agent_run_invocation_id: str,
    native_stats_repository: NativeStatsRepository | None = None,
) -> AgentRunInvocationResult | MemoryAwareAgentRunInvocationResult:
    return _invoke_memory_aware_agent_run(
        native_stats_repository=native_stats_repository,
        home=home,
        request_payload=request_payload,
        profile_plan=profile_plan,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        mounted_runtime=mounted_runtime,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        agent_run_invocation_id=agent_run_invocation_id,
        direct_http_authorized=True,
    )


def _invoke_memory_aware_agent_run(
    *,
    home: Path | None,
    request_payload: Any,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    mounted_runtime: MountedPluginRuntime,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path],
    vault: SecretVault | None,
    agent_run_invocation_id: str | None,
    direct_http_authorized: bool,
    native_stats_repository: NativeStatsRepository | None = None,
) -> AgentRunInvocationResult | MemoryAwareAgentRunInvocationResult:
    admission = _admit_memory_aware_agent_run_command(
        command_origin=command_origin,
        direct_http_authorized=direct_http_authorized,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
    )
    if isinstance(admission, AgentRunInvocationResult):
        return admission
    decision = admission
    try:
        request = AgentRunRequest.from_payload(request_payload)
        if type(profile_plan) is not MemoryAwareAgentRunProfilePlan:
            raise ValueError
        profile_plan.__post_init__()
        app_home = resolve_home(home)
        if isinstance(plugin_source_roots, str | bytes | Path):
            raise ValueError
        source_roots = tuple(Path(root).expanduser() for root in plugin_source_roots)
        canonical_source_roots = tuple(root.resolve() for root in source_roots)
        if (
            not source_roots
            or len(canonical_source_roots) != len(set(canonical_source_roots))
            or any(not root.is_dir() for root in source_roots)
            or type(mounted_runtime) is not MountedPluginRuntime
        ):
            raise ValueError
        invocation_id = (
            str(uuid.uuid4())
            if agent_run_invocation_id is None
            else _canonical_uuid(agent_run_invocation_id)
        )
        initiator = AgentRunInitiator.for_local_operator(command_origin=decision.origin)
    except AgentRunContractValidationError, OSError, RuntimeError, TypeError, ValueError:
        return invocation_result(
            app_home=None,
            decision=decision,
            caller_plugin_id=None,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="payload_invalid",
            reason=PAYLOAD_INVALID_REASON,
        )

    owners: list[object] = []
    try:
        profile = _prepare_agent_run_memory_aware_profile(
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            profile_plan=profile_plan,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
        )
        owners.append(profile)
        binding, authority_scope = profile._binding_and_authority()
        outer = profile._outer_prebinding()
        result_metadata = _memory_aware_result_metadata(
            binding=binding,
            authority_scope=authority_scope,
        )
        recall_coordination, observe_coordination = profile._prepare_execution_coordinations()
    except Exception:
        _revoke_owners(owners)
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=None,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="not_routed",
            reason=NOT_ROUTED_REASON,
        )
    except BaseException:
        _revoke_owners(owners)
        raise

    try:
        prepared = _prepare_agent_run_memory_aware_execution(
            home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            initiator=initiator,
            outer_prebinding=outer,
            binding=binding,
            authority_scope=authority_scope,
            recall=recall_coordination,
            observe=observe_coordination,
        )
        owners.append(prepared)
    except _AgentRunMemoryAwareExecutionAuthorityDenied:
        _revoke_owners(owners)
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=None,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="admission_denied",
            reason=ADMISSION_DENIED_REASON,
        )
    except Exception:
        _revoke_owners(owners)
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=None,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="not_routed",
            reason=NOT_ROUTED_REASON,
        )
    except BaseException:
        _revoke_owners(owners)
        raise

    try:
        coordinated = _coordinate_agent_run_memory_aware_execution(
            native_stats_repository=native_stats_repository,
            prepared_execution=prepared,
            request=request,
            agent_run_invocation_id=invocation_id,
            vault=vault,
        )
        return MemoryAwareAgentRunInvocationResult(
            app_home=coordinated.app_home,
            command_name=AGENT_RUN_INVOKE_COMMAND,
            command_origin=decision.origin,
            command_allowed=decision.allowed,
            command_reason=decision.reason,
            initiator_kind=initiator.kind,
            initiator_id=initiator.actor_id,
            caller_plugin_id=None,
            requested_agent_provider_id=agent_provider_id,
            requested_model_provider_id=model_provider_id,
            selected_model_id=model_id,
            invocation_state=coordinated.invocation_state,
            invocation_reason=coordinated.invocation_reason,
            agent_run_invocation_id=coordinated.agent_run_invocation_id,
            job_id=coordinated.job_id,
            run_id=coordinated.run_id,
            move_id=coordinated.move_id,
            child_model_invocation_id=coordinated.child_model_invocation_id,
            response_envelope=coordinated.response_envelope,
            trace_event_id=coordinated.trace_event_id,
            trace_event_sequence=coordinated.trace_event_sequence,
            execution_profile=result_metadata.execution_profile,
            agent_provider_plugin_id=result_metadata.agent_provider_plugin_id,
            model_provider_plugin_id=result_metadata.model_provider_plugin_id,
            binding_schema_id=result_metadata.binding_schema_id,
            binding_digest=result_metadata.binding_digest,
            authority_scope_schema_id=result_metadata.authority_scope_schema_id,
            authority_scope_digest=result_metadata.authority_scope_digest,
            model_authority_scope_schema_id=(result_metadata.model_authority_scope_schema_id),
            model_authority_scope_digest=result_metadata.model_authority_scope_digest,
            runtime_requirement_digest=result_metadata.runtime_requirement_digest,
            memory_recall_lanes=result_metadata.memory_recall_lanes,
            memory_observe_lanes=result_metadata.memory_observe_lanes,
        )
    finally:
        _revoke_owners(owners)


def _command_decision(
    *,
    command_origin: str | None,
    direct_http_authorized: bool,
) -> CommandDecision:
    policy = AGENT_RUN_DIRECT_COMMAND_POLICY if direct_http_authorized else AGENT_RUN_COMMAND_POLICY
    try:
        return policy.decide(
            CommandRequest(
                command_name=AGENT_RUN_INVOKE_COMMAND,
                origin=command_origin,
            )
        )
    except CommandValidationError:
        return CommandDecision(
            command_name=AGENT_RUN_INVOKE_COMMAND,
            origin=(
                command_origin
                if command_origin in {LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN}
                else "invalid"
            ),
            allowed=False,
            reason=COMMAND_DENIED_REASON,
        )


def _admit_memory_aware_agent_run_command(
    *,
    command_origin: str | None,
    direct_http_authorized: bool,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
) -> CommandDecision | AgentRunInvocationResult:
    """Run the effect-free outer gate before any runtime may be mounted."""

    decision = _command_decision(
        command_origin=command_origin,
        direct_http_authorized=direct_http_authorized,
    )
    if decision.allowed:
        return decision
    return invocation_result(
        app_home=None,
        decision=decision,
        caller_plugin_id=None,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        state="command_denied",
        reason=COMMAND_DENIED_REASON,
    )


def _canonical_uuid(value: str) -> str:
    if type(value) is not str or str(uuid.UUID(value)) != value:
        raise ValueError
    return value


def _revoke_owners(owners: Iterable[object]) -> None:
    for owner in reversed(tuple(owners)):
        with suppress(BaseException):
            object.__getattribute__(owner, "_revoke")()


def _memory_aware_result_metadata(
    *,
    binding: object,
    authority_scope: object,
) -> _MemoryAwareAgentRunResultMetadata:
    from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
        AgentRunMemoryAwareAuthorityScope,
    )
    from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
        AgentRunMemoryAwareBinding,
    )

    if (
        type(binding) is not AgentRunMemoryAwareBinding
        or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
    ):
        raise ValueError
    model_scope = ModelInferenceAuthorityScope.from_payload(
        authority_scope.payload["model_authority_scope"]
    )
    return _MemoryAwareAgentRunResultMetadata(
        execution_profile=binding.payload["execution_profile"],
        agent_provider_plugin_id=binding.payload["agent_provider"]["provider_plugin_id"],
        model_provider_plugin_id=binding.payload["model_provider"]["provider_plugin_id"],
        binding_schema_id=binding.payload["schema_id"],
        binding_digest=binding.digest,
        authority_scope_schema_id=authority_scope.schema_id,
        authority_scope_digest=authority_scope.digest,
        model_authority_scope_schema_id=model_scope.schema_id,
        model_authority_scope_digest=model_scope.digest,
        runtime_requirement_digest=binding.payload["runtime_requirement_digest"],
        memory_recall_lanes=_memory_lane_results(
            binding.payload["memory_recall_providers"],
            recall=True,
        ),
        memory_observe_lanes=_memory_lane_results(
            binding.payload["memory_observe_providers"],
            recall=False,
        ),
    )


def _memory_lane_results(
    entries: object,
    *,
    recall: bool,
) -> tuple[MemoryAwareAgentRunLaneResult, ...]:
    if not isinstance(entries, Sequence) or isinstance(entries, str | bytes | bytearray):
        raise ValueError
    results: list[MemoryAwareAgentRunLaneResult] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise ValueError
        binding = (
            MemoryRecallBinding.from_payload(entry["binding"])
            if recall
            else MemoryObserveBinding.from_payload(entry["binding"])
        )
        scope = (
            MemoryRecallAuthorityScope.from_binding(binding)
            if recall
            else MemoryObserveAuthorityScope.from_binding(binding)
        )
        if (
            entry["binding_digest"] != binding.digest
            or entry["authority_scope_schema_id"] != scope.schema_id
            or entry["authority_scope_digest"] != scope.digest
        ):
            raise ValueError
        payload = binding.payload
        results.append(
            MemoryAwareAgentRunLaneResult(
                role=entry["role"],
                capability_name=payload["provider"]["capability_name"],
                provider_id=payload["provider"]["provider_id"],
                provider_plugin_id=payload["provider"]["provider_plugin_id"],
                participant_ordinal=payload["participant"]["ordinal"],
                participant_required=payload["participant"]["required"],
                memory_scope_digest=payload["memory_scope_digest"],
                binding_schema_id=binding.schema_id,
                binding_digest=binding.digest,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
            )
        )
    return tuple(results)
