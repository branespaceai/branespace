from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

from branespace.app.server.features.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.services.agent_runs.core import (
    AgentRunInspectionDispatchReason,
    AgentRunInspectionProfileKind,
    AgentRunInspectionResult,
    ProfileAwareAgentRunInspectionResult,
    inspect_agent_run_by_profile,
)
from branespace.app.services.agent_runs.sequential.composition_option_values import (
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
    SequentialRunCompositionOptions,
    SequentialRunCompositionOptionsResult,
    SequentialRunCompositionOptionsState,
    SequentialRunMemoryScopeCandidate,
)
from branespace.app.services.agent_runs.sequential.composition_options import (
    query_sequential_run_composition_options,
)
from branespace.app.services.agent_runs.sequential.http_authority_scope import (
    constant_time_text_equal as _constant_time_text_equal,
)
from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    SEQUENTIAL_HTTP_OPERATION_APPROVAL_DECISION_SCHEMA_ID,
    SequentialHttpCancellationCommand,
    SequentialHttpInitialApprovalCommand,
    SequentialHttpOperationApprovalDecisionCommand,
    SequentialHttpOperationApprovalDecisionResult,
    SequentialHttpOperationApprovalQueryResult,
    SequentialHttpStartCommand,
    canonical_uuid,
    unavailable_sequential_http_initial_approval_result,
)
from branespace.app.services.agent_runs.sequential.http_challenge_custody import (
    SequentialHttpChallengeCustodyManager,
)
from branespace.app.services.agent_runs.sequential.http_command_projections import (
    sequential_http_unavailable_result,
)
from branespace.app.services.agent_runs.sequential.http_commands import (
    SequentialHttpAgentRunCommandCoordinator,
)
from branespace.app.services.agent_runs.sequential.http_live_inspection import (
    SQLiteSequentialHttpLiveInspector,
)
from branespace.app.services.agent_runs.sequential.initial_challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.local_access.web_shell_presenter import (
    WebShellPresenterProof,
)
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
)
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID,
    SequentialRunApprovalDecisionResult,
    SequentialRunApprovalDecisionValue,
    parse_sequential_run_challenge_packet,
    parse_sequential_run_prepare_request,
)
from branespace.surfaces.http.features.agent_runs.sequential_contracts import (
    ProfileAwareAgentRunInspectionKind,
    ProfileAwareAgentRunInspectionProjection,
    SequentialComputerOperationApprovalDecisionProjection,
    SequentialComputerOperationApprovalDecisionState,
    SequentialComputerOperationApprovalQueryProjection,
    SequentialComputerOperationApprovalQueryState,
    SequentialRunChallengePreparationProjection,
    SequentialRunChallengePreparationState,
    SequentialRunCompositionOptionsProjection,
    SequentialRunComputerOptionProjection,
    SequentialRunMemoryBoundOptionProjection,
    SequentialRunModelOptionProjection,
)


class AppSequentialAgentRunsHttpEndpoint:
    """Server-generation owner for the ADR-123 sequential HTTP surface."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        mounted_runtime: MountedPluginRuntime,
        authority_scope: str,
        challenge_custody: SequentialHttpChallengeCustodyManager,
        command_coordinator: SequentialHttpAgentRunCommandCoordinator,
        execution_lanes: SequentialHttpServerExecutionLanes,
        shell_origin: str | None,
    ) -> None:
        if type(execution_lanes) is not SequentialHttpServerExecutionLanes:
            raise TypeError("sequential HTTP execution lanes are unavailable.")
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime
        self._authority_scope = authority_scope
        self._challenge_custody = challenge_custody
        self._command_coordinator = command_coordinator
        self._execution_lanes = execution_lanes
        self._shell_origin = shell_origin
        self._live_inspector = SQLiteSequentialHttpLiveInspector(app_home=app_home)

    async def composition_options(
        self,
        *,
        authority_scope: str,
        agent_provider_id: str,
        memory_scope_candidates: tuple[tuple[str, str, str], ...],
    ) -> SequentialRunCompositionOptionsProjection | None:
        if not self._authority_matches(authority_scope):
            return None
        try:
            candidates = _sequential_memory_scope_candidate_snapshot(memory_scope_candidates)
        except Exception:
            return None
        result = await asyncio.to_thread(
            query_sequential_run_composition_options,
            home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            agent_provider_id=agent_provider_id,
            memory_scope_candidates=candidates,
        )
        return sequential_run_composition_options_projection_from_result(result)

    async def prepare_challenge(
        self,
        *,
        authority_scope: str,
        shell_origin: str | None,
        prepare_request_payload: Mapping[str, Any],
    ) -> SequentialRunChallengePreparationProjection:
        if not self._authority_matches(authority_scope) or not self._origin_admitted(shell_origin):
            return _unavailable_preparation()
        try:
            request = parse_sequential_run_prepare_request(prepare_request_payload)
            selected_session = request.payload["presenter_session_id"]
            if selected_session is not None and shell_origin is None:
                return _unavailable_preparation()
            if selected_session is None and any(
                predicate["approval_requirement"] != "run_delegated"
                for predicate in request.payload["computer_predicates"]
            ):
                return _unavailable_preparation()
            result = await asyncio.to_thread(self._challenge_custody.prepare, request)
            state = SequentialRunChallengePreparationState(result.state.value)
            prepare_result = result.prepare_result
            if result.state is SequentialRunInitialChallengePreparationState.PREPARED:
                plan = prepare_result.plan.payload if prepare_result is not None else None
                if (
                    plan is None
                    or plan["command_origin"] != "local.http"
                    or not _constant_time_text_equal(plan["authority_scope"], authority_scope)
                    or plan["presenter_session_id"] != selected_session
                ):
                    raise ValueError("sequential challenge preparation drifted.")
            return SequentialRunChallengePreparationProjection(
                state=state,
                prepare_result=prepare_result,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            return _unavailable_preparation()

    async def decide_initial_approval(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        challenge_id: str,
        decision_payload: Mapping[str, Any],
    ) -> SequentialRunApprovalDecisionResult:
        if not self._authority_matches(authority_scope) or not self._origin_matches(shell_origin):
            return unavailable_sequential_http_initial_approval_result(
                challenge_id=canonical_uuid("challenge_id", challenge_id)
            )
        exact_challenge_id = canonical_uuid("challenge_id", challenge_id)
        try:
            return await self._execution_lanes.run_control(
                self._decide_initial_approval_sync,
                authority_scope=authority_scope,
                shell_origin=shell_origin,
                exact_challenge_id=exact_challenge_id,
                decision_payload=decision_payload,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            return unavailable_sequential_http_initial_approval_result(
                challenge_id=exact_challenge_id
            )

    async def start(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        challenge_packet_payload: Mapping[str, Any],
    ) -> AgentRunSequentialCommandResult:
        if not self._authority_matches(authority_scope):
            return sequential_http_unavailable_result(AgentRunSequentialCommandNamespace.START)
        try:
            return await self._execution_lanes.run_start(
                self._start_sync,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                challenge_packet_payload=challenge_packet_payload,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            return sequential_http_unavailable_result(AgentRunSequentialCommandNamespace.START)

    async def pending_computer_operation_approval(
        self,
        *,
        authority_scope: str,
        shell_origin: str | None,
        challenge_id: str,
        presenter_session_id: str,
    ) -> SequentialComputerOperationApprovalQueryProjection:
        if not self._authority_matches(authority_scope) or not self._origin_admitted(shell_origin):
            return _operation_query_projection(
                state=SequentialComputerOperationApprovalQueryState.UNAVAILABLE
            )
        try:
            return await self._execution_lanes.run_control(
                self._pending_computer_operation_approval_sync,
                challenge_id=challenge_id,
                presenter_session_id=presenter_session_id,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            return _operation_query_projection(
                state=SequentialComputerOperationApprovalQueryState.UNAVAILABLE
            )

    async def decide_computer_operation_approval(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        challenge_id: str,
        approval_id: str,
        decision_payload: Mapping[str, Any],
    ) -> SequentialComputerOperationApprovalDecisionProjection:
        if not self._authority_matches(authority_scope) or not self._origin_matches(shell_origin):
            return _operation_decision_unavailable(canonical_uuid("approval_id", approval_id))
        exact_approval_id = canonical_uuid("approval_id", approval_id)
        try:
            return await self._execution_lanes.run_control(
                self._decide_computer_operation_approval_sync,
                authority_scope=authority_scope,
                shell_origin=shell_origin,
                challenge_id=challenge_id,
                exact_approval_id=exact_approval_id,
                decision_payload=decision_payload,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            return _operation_decision_unavailable(exact_approval_id)

    async def cancel(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        job_id: str,
        cancel_request_payload: Mapping[str, Any],
    ) -> AgentRunSequentialCommandResult:
        if not self._authority_matches(authority_scope):
            return sequential_http_unavailable_result(
                AgentRunSequentialCommandNamespace.CANCELLATION
            )
        try:
            return await self._execution_lanes.run_control(
                self._cancel_sync,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                job_id=job_id,
                cancel_request_payload=cancel_request_payload,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            return sequential_http_unavailable_result(
                AgentRunSequentialCommandNamespace.CANCELLATION
            )

    def _decide_initial_approval_sync(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        exact_challenge_id: str,
        decision_payload: Mapping[str, Any],
    ) -> SequentialRunApprovalDecisionResult:
        payload = _exact_mapping(
            decision_payload,
            fields={
                "schema_id",
                "schema_version",
                "challenge_packet",
                "decision",
                "presenter_proof",
            },
        )
        if (
            payload["schema_id"] != SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID
            or type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
        ):
            raise ValueError("initial approval decision schema is unavailable.")
        packet = parse_sequential_run_challenge_packet(payload["challenge_packet"])
        proof = WebShellPresenterProof.from_payload(payload["presenter_proof"])
        decision = SequentialRunApprovalDecisionValue(payload["decision"])
        if (
            packet.challenge_id != exact_challenge_id
            or not _constant_time_text_equal(proof.authority_scope, authority_scope)
            or not _constant_time_text_equal(proof.shell_origin, shell_origin)
        ):
            raise ValueError("initial approval decision correlation failed.")
        result = self._challenge_custody.decide_initial_approval(
            challenge_id=exact_challenge_id,
            command=SequentialHttpInitialApprovalCommand(
                challenge_packet=packet,
                decision=decision,
                presenter_proof=proof,
            ),
        )
        if result.challenge_id != exact_challenge_id:
            raise ValueError("initial approval decision readback drifted.")
        return result

    def _start_sync(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        challenge_packet_payload: Mapping[str, Any],
    ) -> AgentRunSequentialCommandResult:
        return self._command_coordinator.start(
            command=SequentialHttpStartCommand(
                challenge_packet=parse_sequential_run_challenge_packet(challenge_packet_payload)
            ),
            verified_authority_scope=authority_scope,
            idempotency_key=idempotency_key,
        )

    def _pending_computer_operation_approval_sync(
        self,
        *,
        challenge_id: str,
        presenter_session_id: str,
    ) -> SequentialComputerOperationApprovalQueryProjection:
        result = self._challenge_custody.get_computer_operation_approval(
            challenge_id=canonical_uuid("challenge_id", challenge_id),
            presenter_session_id=canonical_uuid(
                "presenter_session_id",
                presenter_session_id,
            ),
        )
        return _operation_query_projection_from_result(result)

    def _decide_computer_operation_approval_sync(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        challenge_id: str,
        exact_approval_id: str,
        decision_payload: Mapping[str, Any],
    ) -> SequentialComputerOperationApprovalDecisionProjection:
        exact_challenge_id = canonical_uuid("challenge_id", challenge_id)
        payload = _exact_mapping(
            decision_payload,
            fields={
                "schema_id",
                "schema_version",
                "approval_id",
                "approval_plan_commitment",
                "decision",
                "presenter_proof",
            },
        )
        proof = WebShellPresenterProof.from_payload(payload["presenter_proof"])
        if (
            payload["schema_id"] != SEQUENTIAL_HTTP_OPERATION_APPROVAL_DECISION_SCHEMA_ID
            or type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
            or payload["approval_id"] != exact_approval_id
            or not _constant_time_text_equal(proof.authority_scope, authority_scope)
            or not _constant_time_text_equal(proof.shell_origin, shell_origin)
        ):
            raise ValueError("computer-operation approval correlation failed.")
        result = self._challenge_custody.decide_computer_operation_approval(
            challenge_id=exact_challenge_id,
            command=SequentialHttpOperationApprovalDecisionCommand(
                schema_id=payload["schema_id"],
                schema_version=payload["schema_version"],
                approval_id=payload["approval_id"],
                approval_plan_commitment=payload["approval_plan_commitment"],
                decision=SequentialRunApprovalDecisionValue(payload["decision"]),
                presenter_proof=proof,
            ),
        )
        return _operation_decision_projection_from_result(result)

    def _cancel_sync(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        job_id: str,
        cancel_request_payload: Mapping[str, Any],
    ) -> AgentRunSequentialCommandResult:
        payload = _exact_mapping(
            cancel_request_payload,
            fields={
                "schema_id",
                "schema_version",
                "job_id",
                "run_id",
                "expected_delegation_revision",
            },
        )
        if (
            payload["schema_id"] != "agent.run.cancel_request.sequential_trusted_host.v1"
            or type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
            or payload["job_id"] != canonical_uuid("job_id", job_id)
        ):
            raise ValueError("sequential cancellation correlation failed.")
        return self._command_coordinator.cancel(
            command=SequentialHttpCancellationCommand(
                job_id=payload["job_id"],
                run_id=payload["run_id"],
                expected_delegation_revision=payload["expected_delegation_revision"],
            ),
            verified_authority_scope=authority_scope,
            idempotency_key=idempotency_key,
        )

    async def inspect(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> ProfileAwareAgentRunInspectionProjection:
        result = await asyncio.to_thread(
            self._inspect_sync,
            job_id=job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )
        return profile_aware_agent_run_inspection_projection_from_result(result)

    def _inspect_sync(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> ProfileAwareAgentRunInspectionResult:
        try:
            live = self._challenge_custody.inspect_live_sequential_run(
                inspector=self._live_inspector,
                job_id=job_id,
                after_sequence=after_sequence,
                page_limit=page_limit,
            )
        except Exception:
            live = None
        if live is not None:
            return ProfileAwareAgentRunInspectionResult(
                app_home=self._app_home,
                job_id=job_id,
                profile_kind=AgentRunInspectionProfileKind.SEQUENTIAL,
                execution_profile=AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
                legacy_inspection=None,
                sequential_inspection=live,
                reason_code=None,
            )
        return inspect_agent_run_by_profile(
            self._app_home,
            job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )

    def _authority_matches(self, value: object) -> bool:
        return _constant_time_text_equal(value, self._authority_scope)

    def _origin_matches(self, value: object) -> bool:
        return self._shell_origin is not None and _constant_time_text_equal(
            value, self._shell_origin
        )

    def _origin_admitted(self, value: object) -> bool:
        return value is None or self._origin_matches(value)


def sequential_run_composition_options_projection_from_result(
    result: SequentialRunCompositionOptionsResult,
) -> SequentialRunCompositionOptionsProjection | None:
    if (
        type(result) is not SequentialRunCompositionOptionsResult
        or type(result.state) is not SequentialRunCompositionOptionsState
    ):
        raise TypeError("sequential agent Run composition options are unavailable.")
    if result.state is SequentialRunCompositionOptionsState.UNAVAILABLE:
        if (
            result.reason != SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON
            or result.options is not None
        ):
            raise TypeError("sequential agent Run composition options are unavailable.")
        return None
    if (
        result.state is not SequentialRunCompositionOptionsState.READY
        or result.reason is not None
        or type(result.options) is not SequentialRunCompositionOptions
    ):
        raise TypeError("sequential agent Run composition options are unavailable.")

    options = result.options
    try:
        exact_options = SequentialRunCompositionOptions(
            schema_id=object.__getattribute__(options, "schema_id"),
            schema_version=object.__getattribute__(options, "schema_version"),
            execution_profile=object.__getattribute__(options, "execution_profile"),
            host_generation_id=object.__getattribute__(options, "host_generation_id"),
            agent_provider_id=object.__getattribute__(options, "agent_provider_id"),
            model_options=object.__getattribute__(options, "model_options"),
            memory_disabled_available=object.__getattribute__(
                options,
                "memory_disabled_available",
            ),
            memory_bound_options=object.__getattribute__(options, "memory_bound_options"),
            computer_options=object.__getattribute__(options, "computer_options"),
        )
    except Exception:
        raise TypeError("sequential agent Run composition options are unavailable.") from None
    if exact_options != options:
        raise TypeError("sequential agent Run composition options are unavailable.")
    options = exact_options

    return SequentialRunCompositionOptionsProjection(
        execution_profile=options.execution_profile,
        host_generation_id=options.host_generation_id,
        agent_provider_id=options.agent_provider_id,
        model_options=tuple(
            SequentialRunModelOptionProjection(
                model_provider_id=item.model_provider_id,
                model_id=item.model_id,
                model_provider_class=item.model_provider_class,
                model_data_egress_class=item.model_data_egress_class,
            )
            for item in options.model_options
        ),
        memory_disabled_available=options.memory_disabled_available,
        memory_bound_options=tuple(
            SequentialRunMemoryBoundOptionProjection(
                memory_recall_provider_id=item.memory_recall_provider_id,
                memory_observe_provider_id=item.memory_observe_provider_id,
                memory_plugin_id=item.memory_plugin_id,
                memory_scope_id=item.memory_scope_id,
            )
            for item in options.memory_bound_options
        ),
        computer_options=tuple(
            SequentialRunComputerOptionProjection(
                resource_reference=item.resource_reference,
                descriptor=item.descriptor,
            )
            for item in options.computer_options
        ),
    )


def _sequential_memory_scope_candidate_snapshot(
    value: object,
) -> tuple[SequentialRunMemoryScopeCandidate, ...]:
    """Validate the HTTP surface's optional one-candidate Memory probe."""

    if type(value) is not tuple or len(value) > 1:
        raise TypeError("sequential agent Run composition options are unavailable.")
    candidates: list[SequentialRunMemoryScopeCandidate] = []
    for raw in value:
        if type(raw) is not tuple or len(raw) != 3 or any(type(item) is not str for item in raw):
            raise TypeError("sequential agent Run composition options are unavailable.")
        candidates.append(
            SequentialRunMemoryScopeCandidate(
                memory_recall_provider_id=raw[0],
                memory_observe_provider_id=raw[1],
                memory_scope_id=raw[2],
            )
        )
    return tuple(candidates)


def profile_aware_agent_run_inspection_projection_from_result(
    result: ProfileAwareAgentRunInspectionResult,
) -> ProfileAwareAgentRunInspectionProjection:
    """Map one exact metadata-only dispatcher result without widening its wire shape."""

    if type(result) is not ProfileAwareAgentRunInspectionResult:
        raise TypeError("profile-aware agent Run inspection is unavailable.")
    kind = result.profile_kind
    if kind is AgentRunInspectionProfileKind.SEQUENTIAL:
        inspection = result.sequential_inspection
        if inspection is None:
            raise ValueError("sequential agent Run inspection is unavailable.")
        return ProfileAwareAgentRunInspectionProjection(
            profile_kind=ProfileAwareAgentRunInspectionKind.SEQUENTIAL,
            execution_profile=result.execution_profile,
            sequential_payload=MappingProxyType(dict(inspection.to_payload())),
            legacy_payload=None,
        )
    if kind is AgentRunInspectionProfileKind.LEGACY:
        inspection = result.legacy_inspection
        if type(inspection) is not AgentRunInspectionResult:
            raise ValueError("legacy agent Run inspection is unavailable.")
        payload = _legacy_inspection_payload(inspection)
        return ProfileAwareAgentRunInspectionProjection(
            profile_kind=ProfileAwareAgentRunInspectionKind.LEGACY,
            execution_profile=None,
            sequential_payload=None,
            legacy_payload=MappingProxyType(payload),
        )

    state = "invalid" if kind is AgentRunInspectionProfileKind.INVALID else "unavailable"
    if kind not in {
        AgentRunInspectionProfileKind.INVALID,
        AgentRunInspectionProfileKind.UNAVAILABLE,
    }:
        raise ValueError("profile-aware agent Run inspection is unavailable.")
    reason = _safe_dispatch_reason(result.reason_code, state=state)
    payload = {
        "app_home": str(result.app_home),
        "job_id": result.job_id,
        "inspection_state": state,
        "inspection_reason": reason,
        "agent_run_invocation_id": None,
        "run_id": None,
        "move_id": None,
        "child_model_invocation_id": None,
        "job_state": None,
        "run_state": None,
        "move_state": None,
        "relation_id": None,
        "outer_trace_event_id": None,
        "failure_closure_event_id": None,
        "errors": [reason],
    }
    return ProfileAwareAgentRunInspectionProjection(
        profile_kind=ProfileAwareAgentRunInspectionKind(kind.value),
        execution_profile=None,
        sequential_payload=None,
        legacy_payload=MappingProxyType(payload),
    )


def _legacy_inspection_payload(result: AgentRunInspectionResult) -> dict[str, Any]:
    return {
        "app_home": str(result.app_home),
        "job_id": result.job_id,
        "inspection_state": result.inspection_state,
        "inspection_reason": result.inspection_reason,
        "agent_run_invocation_id": result.agent_run_invocation_id,
        "run_id": result.run_id,
        "move_id": result.move_id,
        "child_model_invocation_id": result.child_model_invocation_id,
        "job_state": result.job_state,
        "run_state": result.run_state,
        "move_state": result.move_state,
        "relation_id": result.relation_id,
        "outer_trace_event_id": result.outer_trace_event_id,
        "failure_closure_event_id": result.failure_closure_event_id,
        "errors": list(result.errors),
    }


def _safe_dispatch_reason(
    value: AgentRunInspectionDispatchReason | None,
    *,
    state: str,
) -> str:
    allowed = {
        AgentRunInspectionDispatchReason.DATABASE_MISSING,
        AgentRunInspectionDispatchReason.DATABASE_UNAVAILABLE,
        AgentRunInspectionDispatchReason.DATABASE_INCOMPATIBLE,
        AgentRunInspectionDispatchReason.JOB_NOT_FOUND,
        AgentRunInspectionDispatchReason.PROFILE_INVALID,
    }
    if value in allowed:
        return value.value
    return "agent_run_profile_invalid" if state == "invalid" else "agent_run_facts_unavailable"


def _unavailable_preparation() -> SequentialRunChallengePreparationProjection:
    return SequentialRunChallengePreparationProjection(
        state=SequentialRunChallengePreparationState.UNAVAILABLE,
        prepare_result=None,
    )


def _operation_query_projection_from_result(
    result: SequentialHttpOperationApprovalQueryResult,
) -> SequentialComputerOperationApprovalQueryProjection:
    if type(result) is not SequentialHttpOperationApprovalQueryResult:
        raise TypeError("computer-operation approval query is unavailable.")
    state = SequentialComputerOperationApprovalQueryState(result.state.value)
    if result.packet is None:
        return _operation_query_projection(state=state)
    return SequentialComputerOperationApprovalQueryProjection(
        state=state,
        approval_id=result.approval_id,
        packet_payload=result.packet.payload,
        computer_contract_id=result.packet.plan.contract_id,
    )


def _operation_query_projection(
    *,
    state: SequentialComputerOperationApprovalQueryState,
) -> SequentialComputerOperationApprovalQueryProjection:
    return SequentialComputerOperationApprovalQueryProjection(
        state=state,
        approval_id=None,
        packet_payload=None,
        computer_contract_id=None,
    )


def _operation_decision_projection_from_result(
    result: SequentialHttpOperationApprovalDecisionResult,
) -> SequentialComputerOperationApprovalDecisionProjection:
    if type(result) is not SequentialHttpOperationApprovalDecisionResult:
        raise TypeError("computer-operation approval decision is unavailable.")
    return SequentialComputerOperationApprovalDecisionProjection(
        approval_id=result.approval_id,
        state=SequentialComputerOperationApprovalDecisionState(result.state.value),
    )


def _operation_decision_unavailable(
    approval_id: str,
) -> SequentialComputerOperationApprovalDecisionProjection:
    return SequentialComputerOperationApprovalDecisionProjection(
        approval_id=approval_id,
        state=SequentialComputerOperationApprovalDecisionState.UNAVAILABLE,
    )


def _exact_mapping(
    value: Mapping[str, Any],
    *,
    fields: set[str],
) -> dict[str, Any]:
    if not isinstance(value, Mapping) or set(value) != fields:
        raise ValueError("sequential HTTP command shape is unavailable.")
    return {field: value[field] for field in fields}


__all__ = (
    "AppSequentialAgentRunsHttpEndpoint",
    "profile_aware_agent_run_inspection_projection_from_result",
    "sequential_run_composition_options_projection_from_result",
)
