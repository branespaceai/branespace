"""Narrow validation helpers for private response-construction operations."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.agents.runs.sequential.construction.preparation.preflight import (
    _SequentialResponseConstructionPreflightEvidence,
)
from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
    _SequentialRunResponseConstructionOperationFacts,
    _SequentialRunResponseConstructionPlanSeal,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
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
from branespace.kernel.domain.construction_flows.plans import SealedConstructionPlan
from branespace.kernel.domain.construction_flows.primitives import Sha256Digest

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
