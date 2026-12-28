"""Validate private response-construction operations and their sink results."""

from __future__ import annotations

import json
from pathlib import Path

from branespace.app.services.agents.runs.sequential.construction.preparation.preflight import (
    _SequentialResponseConstructionPreflightEvidence,
)
from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
    _SequentialRunResponseConstructionOperationFacts,
    _SequentialRunResponseConstructionPlanSeal,
)
from branespace.app.services.construction_flows.contracts import _ConstructionSubjectSnapshot
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
    AgentRunSequentialPublicResponseDisclosure,
    AgentRunSequentialPublicTextSubject,
    agent_run_sequential_response_construction_adapter_identity,
    agent_run_sequential_response_construction_operation_id,
    agent_run_sequential_response_construction_profile_identity,
    agent_run_sequential_response_construction_stage_id,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    sequential_run_response_construction_plan_fingerprint,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    revalidate_sequential_run_response_construction_supervised_challenge,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    revalidate_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.construction_flows.executions import (
    InvokeSinkAction,
    approved_release_commitment,
    generation_commitment,
)
from branespace.kernel.domain.construction_flows.plans import SealedConstructionPlan
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionExecutionId,
    ConstructionWithholdReason,
    Sha256Digest,
)

from .source import (
    _SequentialPublicTextSubjectCodec,
    _SequentialResponseConstructionLifecycle,
)

__all__: tuple[str, ...] = ()


def _require_exact_operation_facts(
    operation_facts: _SequentialRunResponseConstructionOperationFacts,
) -> None:
    if type(operation_facts) is not _SequentialRunResponseConstructionOperationFacts:
        raise ValueError
    plan_seal = operation_facts.plan_seal
    challenge = revalidate_sequential_run_response_construction_supervised_challenge(
        operation_facts.consumed_challenge
    )
    if (
        not callable(
            getattr(operation_facts.inspection_reader, "read_sequential_inspection_snapshot", None)
        )
        or not isinstance(operation_facts.app_home, Path)
        or type(operation_facts.preflight) is not _SequentialResponseConstructionPreflightEvidence
        or type(operation_facts.binding) is not SequentialAgentRunBinding
        or type(operation_facts.authority_scope) is not SequentialAgentRunAuthorityScope
        or type(plan_seal) is not _SequentialRunResponseConstructionPlanSeal
        or challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
        or plan_seal.plan_commitment != challenge.payload["plan_commitment"]
        or plan_seal.fingerprint != challenge.payload["fingerprint"]
        or plan_seal.display_digest != challenge.payload["response_construction_display_digest"]
        or plan_seal.display_digest != operation_facts.preflight.display_digest
        or plan_seal.fingerprint
        != sequential_run_response_construction_plan_fingerprint(plan_seal.plan_commitment)
    ):
        raise ValueError


def _http_operation_input(
    operation_facts: _SequentialRunResponseConstructionOperationFacts,
) -> SequentialHttpConstructionStartIdempotencyInput:
    _require_exact_operation_facts(operation_facts)
    challenge = operation_facts.consumed_challenge.payload
    return SequentialHttpConstructionStartIdempotencyInput(
        {
            "command_origin": challenge["command_origin"],
            "authority_scope": challenge["authority_scope"],
            "challenge_id": challenge["challenge_id"],
            "invocation_id": challenge["invocation_id"],
            "execution_profile": challenge["execution_profile"],
            "binding_digest": operation_facts.binding.digest,
            "plan_commitment": challenge["plan_commitment"],
            "response_construction_display_digest": challenge[
                "response_construction_display_digest"
            ],
            "sink_adapter_id": operation_facts.preflight.display.payload["sink_adapter_id"],
        }
    )


def _plan_matches_operation(plan: SealedConstructionPlan, *, context: object) -> bool:
    displayed = context._challenge.payload
    scope_digest = context._authority_scope.digest
    bindings = (
        plan.initiator.authority,
        plan.source.authority,
        *(stage.selection.reveal_authority for stage in plan.stages),
        plan.gate.authority,
        plan.sink.authority,
    )
    return (
        plan.operation_id
        == agent_run_sequential_response_construction_operation_id(displayed["invocation_id"])
        and plan.profile == agent_run_sequential_response_construction_profile_identity()
        and plan.sink.adapter
        == agent_run_sequential_response_construction_adapter_identity(
            context._preflight.display.payload["sink_adapter_id"]
        )
        and plan.sink.destination_scope_commitment == Sha256Digest(scope_digest)
        and all(binding.scope_commitment == Sha256Digest(scope_digest) for binding in bindings)
        and tuple(stage.selection.stage_id for stage in plan.stages)
        == tuple(
            agent_run_sequential_response_construction_stage_id(ordinal)
            for ordinal in range(1, len(plan.stages) + 1)
        )
    )


def _released_result(
    *,
    snapshot: _ConstructionSubjectSnapshot,
    codec: _SequentialPublicTextSubjectCodec,
    lifecycle: _SequentialResponseConstructionLifecycle,
) -> AgentRunSequentialResponseConstructionCommandResult:
    codec.validate_snapshot(snapshot)
    subject = AgentRunSequentialPublicTextSubject(json.loads(snapshot.payload))
    disclosure = AgentRunSequentialPublicResponseDisclosure(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
            "schema_version": 1,
            "blocks": subject.payload["blocks"],
        }
    )
    return _command_result(
        lifecycle=lifecycle,
        state=AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
        disposition=AgentRunSequentialDisclosureDisposition.RELEASED,
        disclosure=disclosure,
    )


def _command_result(
    *,
    lifecycle: _SequentialResponseConstructionLifecycle,
    state: AgentRunSequentialResponseConstructionCommandResultState,
    disposition: AgentRunSequentialDisclosureDisposition,
    disclosure: AgentRunSequentialPublicResponseDisclosure | None,
) -> AgentRunSequentialResponseConstructionCommandResult:
    result = AgentRunSequentialResponseConstructionCommandResult(
        schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
        schema_version=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
        state=state,
        lifecycle_present=True,
        challenge_id=lifecycle.challenge_id,
        invocation_id=lifecycle.invocation_id,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        delegation_id=lifecycle.delegation_id,
        reason_code=(
            None
            if state is AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED
            else state.value
        ),
        duplicate_state=None,
        resource_quarantined=lifecycle.resource_quarantined,
        disclosure_disposition=disposition,
        disclosure=disclosure,
        observation_lane_state=AgentRunSequentialObservationLaneState(
            lifecycle.observation_lane_state
        ),
    )
    return revalidate_agent_run_sequential_response_construction_command_result(result)


def _sink_action_matches(
    *,
    plan: SealedConstructionPlan,
    action: InvokeSinkAction,
    snapshot: _ConstructionSubjectSnapshot,
    expected_execution_id: ConstructionExecutionId,
) -> bool:
    try:
        generation = action.generation
        expected_generation = generation_commitment(
            execution_id=generation.execution_id,
            execution_commitment=generation.execution_commitment,
            ordinal=generation.ordinal,
            subject_contract=generation.subject_contract,
            subject_commitment=generation.subject_commitment,
            predecessor_commitment=generation.predecessor_commitment,
            producing_stage_commitment=generation.producing_stage_commitment,
        )
        expected_release = approved_release_commitment(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            execution_commitment=action.execution_commitment,
            generation_commitment=generation.generation_commitment,
            gate_result_commitment=action.gate_result_commitment,
            sink_binding_commitment=action.sink_binding_commitment,
        )
        return (
            action.plan_commitment == plan.plan_commitment
            and action.execution_id == expected_execution_id
            and action.sink_binding_commitment == plan.sink_binding_commitment
            and generation.execution_id == action.execution_id
            and generation.execution_commitment == action.execution_commitment
            and generation.ordinal == len(plan.stages)
            and generation.subject_contract == plan.subject_contract
            and generation.subject_commitment == snapshot.commitment
            and expected_generation == generation.generation_commitment
            and expected_release == action.release_commitment
            and snapshot.subject_contract == plan.subject_contract
        )
    except BaseException:
        return False


def _sink_withhold_reason(
    reason: ConstructionAdmissionReason,
    *,
    already_claimed: bool,
) -> ConstructionWithholdReason:
    if already_claimed:
        return ConstructionWithholdReason.SINK_UNAVAILABLE
    if reason is ConstructionAdmissionReason.AUTHORITY_DENIED:
        return ConstructionWithholdReason.SINK_AUTHORITY_DENIED
    if reason is ConstructionAdmissionReason.IDENTITY_DRIFT:
        return ConstructionWithholdReason.SINK_IDENTITY_DRIFT
    return ConstructionWithholdReason.SINK_UNAVAILABLE
