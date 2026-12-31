from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.server.features.agents.agent_runs._sequential_composition_projections import (
    _exact_mapping,
    _operation_decision_projection_from_result,
    _operation_decision_unavailable,
    _operation_query_projection,
    _operation_query_projection_from_result,
    _sequential_memory_scope_candidate_snapshot,
    _unavailable_preparation,
    _unavailable_response_construction_preparation,
    profile_aware_agent_run_inspection_projection_from_result,
    sequential_run_composition_options_projection_from_result,
)
from branespace.app.server.features.agents.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.services.agents.runs.core import (
    AgentRunInspectionProfileKind,
    ProfileAwareAgentRunInspectionResult,
    inspect_agent_run_by_profile,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_contracts import (
    SequentialRunResponseConstructionInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SEQUENTIAL_HTTP_OPERATION_APPROVAL_DECISION_SCHEMA_ID,
    SequentialHttpCancellationCommand,
    SequentialHttpInitialApprovalCommand,
    SequentialHttpOperationApprovalDecisionCommand,
    SequentialHttpResponseConstructionInitialApprovalCommand,
    SequentialHttpResponseConstructionStartCommand,
    SequentialHttpStartCommand,
    canonical_uuid,
    unavailable_sequential_http_initial_approval_result,
)
from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpChallengeCustodyManager,
)
from branespace.app.services.agents.runs.sequential.http.commands.commands import (
    SequentialHttpAgentRunCommandCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.commands.projections import (
    sequential_http_unavailable_result,
)
from branespace.app.services.agents.runs.sequential.http.construction.commands import (
    SequentialHttpResponseConstructionCommandCoordinator,
    _SequentialHttpResponseConstructionPreparedStart,
)
from branespace.app.services.agents.runs.sequential.http.construction.handoff import (
    _SequentialHttpResponseConstructionHandoff,
)
from branespace.app.services.agents.runs.sequential.http.construction.transport_destination import (
    _acknowledge_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_lane_producer,
    _open_sequential_http_response_construction_response_destination,
    _SequentialHttpResponseConstructionLaneProducer,
)
from branespace.app.services.agents.runs.sequential.http.owner.authority_scope import (
    constant_time_text_equal as _constant_time_text_equal,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_inspection import (
    SequentialHttpLiveInspector,
)
from branespace.app.services.agents.runs.sequential.inspection.options import (
    query_sequential_run_composition_options,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProof,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_APPROVAL_DECISION_SCHEMA_ID,
    parse_sequential_run_response_construction_challenge_packet,
    parse_sequential_run_response_construction_prepare_request,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID,
    SequentialRunApprovalDecisionResult,
    SequentialRunApprovalDecisionValue,
    parse_sequential_run_challenge_packet,
    parse_sequential_run_prepare_request,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    ProfileAwareAgentRunInspectionProjection,
    SequentialComputerOperationApprovalDecisionProjection,
    SequentialComputerOperationApprovalQueryProjection,
    SequentialComputerOperationApprovalQueryState,
    SequentialRunChallengePreparationProjection,
    SequentialRunChallengePreparationState,
    SequentialRunCompositionOptionsProjection,
    SequentialRunResponseConstructionChallengePreparationProjection,
    SequentialRunResponseConstructionChallengePreparationState,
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
        storage_provider,
        expected_history=None,
        response_construction_command_coordinator: (
            SequentialHttpResponseConstructionCommandCoordinator | None
        ) = None,
        execution_lanes: SequentialHttpServerExecutionLanes,
        shell_origin: str | None,
        function_tool_control=None,
        lifecycle_admission: PluginLifecycleAdmission | None = None,
    ) -> None:
        if storage_provider is None:
            raise TypeError("Agent Run inspection requires selected storage.")
        self._storage_provider = storage_provider
        self._expected_history = expected_history
        if type(execution_lanes) is not SequentialHttpServerExecutionLanes:
            raise TypeError("sequential HTTP execution lanes are unavailable.")
        self._lifecycle_admission = lifecycle_admission or PluginLifecycleAdmission()
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime
        self._authority_scope = authority_scope
        self._challenge_custody = challenge_custody
        self._command_coordinator = command_coordinator
        self._response_construction_command_coordinator = response_construction_command_coordinator
        self._execution_lanes = execution_lanes
        self._shell_origin = shell_origin
        self._function_tool_control = function_tool_control
        self._live_inspector = SequentialHttpLiveInspector(
            storage_provider=storage_provider, expected_history=expected_history
        )

    async def composition_options(
        self,
        *,
        authority_scope: str,
        agent_provider_id: str,
        memory_scope_candidates: tuple[tuple[str, str, str], ...],
        exact_model_provider_id: str | None = None,
        exact_model_id: str | None = None,
        include_model_advice: bool = False,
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
            exact_model_provider_id=exact_model_provider_id,
            exact_model_id=exact_model_id,
            include_model_advice=include_model_advice,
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

    async def prepare_response_construction_challenge(
        self,
        *,
        authority_scope: str,
        shell_origin: str | None,
        prepare_request_payload: Mapping[str, Any],
    ) -> SequentialRunResponseConstructionChallengePreparationProjection:
        if not self._authority_matches(authority_scope) or not self._origin_admitted(shell_origin):
            return _unavailable_response_construction_preparation()
        try:
            request = parse_sequential_run_response_construction_prepare_request(
                prepare_request_payload
            )
            selected_session = request.payload["presenter_session_id"]
            if selected_session is not None and shell_origin is None:
                return _unavailable_response_construction_preparation()
            if selected_session is None and any(
                predicate["approval_requirement"] != "run_delegated"
                for predicate in request.payload["computer_predicates"]
            ):
                return _unavailable_response_construction_preparation()
            result = await asyncio.to_thread(
                self._challenge_custody.prepare_response_construction,
                request,
            )
            state = SequentialRunResponseConstructionChallengePreparationState(result.state.value)
            prepare_result = result.prepare_result
            if (
                result.state
                is SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED
            ):
                plan = prepare_result.plan.payload if prepare_result is not None else None
                if (
                    plan is None
                    or plan["command_origin"] != "local.http"
                    or not _constant_time_text_equal(plan["authority_scope"], authority_scope)
                    or plan["presenter_session_id"] != selected_session
                ):
                    raise ValueError("response-construction challenge preparation drifted.")
            return SequentialRunResponseConstructionChallengePreparationProjection(
                state=state,
                prepare_result=prepare_result,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            return _unavailable_response_construction_preparation()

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

    async def decide_response_construction_initial_approval(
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
                self._decide_response_construction_initial_approval_sync,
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

    async def start_response_construction(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        challenge_packet_payload: Mapping[str, Any],
    ) -> _SequentialHttpResponseConstructionHandoff:
        coordinator = self._response_construction_command_coordinator
        if not self._authority_matches(authority_scope) or type(coordinator) is not (
            SequentialHttpResponseConstructionCommandCoordinator
        ):
            raise RuntimeError("response-construction start is unavailable.")
        command = SequentialHttpResponseConstructionStartCommand(
            challenge_packet=parse_sequential_run_response_construction_challenge_packet(
                challenge_packet_payload
            )
        )
        prepared = coordinator.prepare_start(
            command=command,
            verified_authority_scope=authority_scope,
            idempotency_key=idempotency_key,
        )
        command_input = coordinator.command_input_for_response_destination(prepared)
        destination = _open_sequential_http_response_construction_response_destination(
            command_input=command_input
        )
        try:
            response_producer = _claim_sequential_http_response_construction_lane_producer(
                destination
            )
        except BaseException:
            response_producer = _claim_sequential_http_response_construction_lane_producer(
                destination
            )
        try:
            coordinator.bind_response_destination(
                prepared,
                response_producer=response_producer,
            )
        except BaseException:
            coordinator.bind_response_destination(
                prepared,
                response_producer=response_producer,
            )
        try:
            await self._execution_lanes.run_start(
                self._start_response_construction_sync,
                prepared=prepared,
                response_producer=response_producer,
            )
        except asyncio.CancelledError:
            raise
        except BaseException:
            pass
        try:
            handoff = _claim_sequential_http_response_construction_handoff(destination)
        except BaseException:
            handoff = _claim_sequential_http_response_construction_handoff(destination)
        try:
            _acknowledge_sequential_http_response_construction_handoff(
                destination,
                handoff=handoff,
            )
        except BaseException:
            _acknowledge_sequential_http_response_construction_handoff(
                destination,
                handoff=handoff,
            )
        return handoff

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
            return await self._execution_lanes.run_query(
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
        if result.payload["challenge_id"] != exact_challenge_id:
            raise ValueError("initial approval decision readback drifted.")
        return result

    def _decide_response_construction_initial_approval_sync(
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
            payload["schema_id"] != SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_APPROVAL_DECISION_SCHEMA_ID
            or type(payload["schema_version"]) is not int
            or payload["schema_version"] != 2
        ):
            raise ValueError("response-construction approval schema is unavailable.")
        packet = parse_sequential_run_response_construction_challenge_packet(
            payload["challenge_packet"]
        )
        proof = WebShellPresenterProof.from_payload(payload["presenter_proof"])
        decision = SequentialRunApprovalDecisionValue(payload["decision"])
        if (
            packet.challenge_id != exact_challenge_id
            or not _constant_time_text_equal(proof.authority_scope, authority_scope)
            or not _constant_time_text_equal(proof.shell_origin, shell_origin)
        ):
            raise ValueError("response-construction approval correlation failed.")
        result = self._challenge_custody.decide_response_construction_initial_approval(
            challenge_id=exact_challenge_id,
            command=SequentialHttpResponseConstructionInitialApprovalCommand(
                challenge_packet=packet,
                decision=decision,
                presenter_proof=proof,
            ),
        )
        if result.payload["challenge_id"] != exact_challenge_id:
            raise ValueError("response-construction approval readback drifted.")
        return result

    def _start_sync(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        challenge_packet_payload: Mapping[str, Any],
    ) -> AgentRunSequentialCommandResult:
        return self._lifecycle_admission.run_agent(
            self._command_coordinator.start,
            command=SequentialHttpStartCommand(
                challenge_packet=parse_sequential_run_challenge_packet(challenge_packet_payload)
            ),
            verified_authority_scope=authority_scope,
            idempotency_key=idempotency_key,
        )

    def _start_response_construction_sync(
        self,
        *,
        prepared: _SequentialHttpResponseConstructionPreparedStart,
        response_producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> None:
        coordinator = self._response_construction_command_coordinator
        if type(coordinator) is not SequentialHttpResponseConstructionCommandCoordinator:
            raise RuntimeError("response-construction start is unavailable.")
        result = self._lifecycle_admission.run_agent(
            coordinator.start,
            prepared=prepared,
            response_producer=response_producer,
        )
        if result is not None:
            raise RuntimeError("response-construction start is unavailable.")

    def _pending_computer_operation_approval_sync(
        self,
        *,
        challenge_id: str,
        presenter_session_id: str,
    ) -> SequentialComputerOperationApprovalQueryProjection:
        challenge_id = canonical_uuid("challenge_id", challenge_id)
        presenter_session_id = canonical_uuid("presenter_session_id", presenter_session_id)
        presenter = self._function_tool_computer_presenter(challenge_id)
        if presenter is not None:
            return _operation_query_projection_from_result(
                presenter.get_computer_operation_approval(presenter_session_id=presenter_session_id)
            )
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
        command = SequentialHttpOperationApprovalDecisionCommand(
            schema_id=payload["schema_id"],
            schema_version=payload["schema_version"],
            approval_id=payload["approval_id"],
            approval_plan_commitment=payload["approval_plan_commitment"],
            decision=SequentialRunApprovalDecisionValue(payload["decision"]),
            presenter_proof=proof,
        )
        presenter = self._function_tool_computer_presenter(exact_challenge_id)
        result = (
            self._challenge_custody.decide_computer_operation_approval(
                challenge_id=exact_challenge_id, command=command
            )
            if presenter is None
            else presenter.decide_computer_operation_approval(command)
        )
        return _operation_decision_projection_from_result(result)

    def _function_tool_computer_presenter(self, challenge_id):
        control = self._function_tool_control
        return None if control is None else control.computer_presenter_for_challenge(challenge_id)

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
            storage_provider=self._storage_provider,
            expected_history=self._expected_history,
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


__all__ = (
    "AppSequentialAgentRunsHttpEndpoint",
    "profile_aware_agent_run_inspection_projection_from_result",
    "sequential_run_composition_options_projection_from_result",
)
