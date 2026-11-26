from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_facts import (
    agent_run_memory_aware_failure_closure_payload,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_outcomes import (
    select_agent_run_memory_aware_failure_reason,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_failure_closure_payload_for_initiator,
)
from branespace.kernel.domain.agents.runs.agent_run_outcomes import (
    select_agent_run_failure_reason,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_PLUGIN_INITIATOR_KIND,
)
from branespace.kernel.ports.extensions.runtime import RuntimeStore
from branespace.kernel.services.agent_runs import (
    AgentRunFactValidationResult,
    AgentRunRelationTargetAlreadyUsed,
    AgentRunTerminalEligibility,
    agent_run_model_relation_participants_from_captured,
    classify_agent_run_terminal_eligibility,
    require_agent_run_relation_targets_unused,
    validate_agent_run_running_prefix,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    AgentRunEventReader,
    AgentRunRelationReader,
)

from .context import AgentRunBoundModelAttemptResult
from .lifecycle import AgentRunLifecycle
from .terminal_values import (
    LIFECYCLE_INVALID_REASON,
    _AgentRunTerminalizationProfile,
    _StructuralAgentFactInvalid,
    captured_child_facts_from_attempt,
    lifecycle_identity,
)


def _select_failure_reason_for_terminalization_profile(
    profile: _AgentRunTerminalizationProfile,
    active_failures: set[str],
) -> str:
    if profile.is_memory_aware:
        return select_agent_run_memory_aware_failure_reason(active_failures)
    return select_agent_run_failure_reason(active_failures)


def _terminalization_profile_matches_durable_parent(
    profile: _AgentRunTerminalizationProfile,
    facts: AgentRunFactValidationResult,
) -> bool:
    if facts.job is None or facts.move is None:
        return False
    job_payload = facts.job.payload
    move_payload = facts.move.payload
    if "initiator" in job_payload:
        initiator_matches = job_payload["initiator"] == profile.initiator.payload
    else:
        initiator_matches = (
            profile.initiator.kind == AGENT_RUN_PLUGIN_INITIATOR_KIND
            and job_payload.get("caller_plugin_id") == profile.caller_plugin_id
        )
    return all(
        (
            initiator_matches,
            job_payload.get("agent_provider_id") == profile.agent_provider_id,
            job_payload.get("agent_provider_plugin_id") == profile.agent_provider_plugin_id,
            job_payload.get("binding_digest") == profile.binding_digest,
            job_payload.get("agent_authority_scope_digest") == profile.agent_authority_scope_digest,
            move_payload.get("agent_provider_id") == profile.agent_provider_id,
            move_payload.get("agent_provider_plugin_id") == profile.agent_provider_plugin_id,
            move_payload.get("model_provider_id") == profile.model_provider_id,
            move_payload.get("model_provider_plugin_id") == profile.model_provider_plugin_id,
            move_payload.get("selected_model_id") == profile.selected_model_id,
            move_payload.get("binding_digest") == profile.binding_digest,
            move_payload.get("model_authority_scope_digest")
            == profile.model_authority_scope_digest,
        )
    )


def _failure_closure_payload_for_terminalization_profile(
    *,
    profile: _AgentRunTerminalizationProfile,
    agent_run_invocation_id: str,
    lifecycle: AgentRunLifecycle,
    failure_reason_code: str,
    memory_selection_recorded: bool,
    model_intent_recorded: bool,
    model_relation_recorded: bool,
    outer_trace_recorded: bool,
) -> Mapping[str, Any]:
    if profile.is_memory_aware:
        assert profile.memory_aware_binding is not None
        assert profile.memory_aware_authority_scope is not None
        return agent_run_memory_aware_failure_closure_payload(
            agent_run_invocation_id=agent_run_invocation_id,
            job_id=lifecycle.job_id,
            run_id=lifecycle.run_id,
            move_id=lifecycle.move_id,
            initiator=profile.initiator,
            binding=profile.memory_aware_binding,
            authority_scope=profile.memory_aware_authority_scope,
            failure_reason_code=failure_reason_code,
            memory_selection_recorded=memory_selection_recorded,
            model_intent_recorded=model_intent_recorded,
            model_relation_recorded=model_relation_recorded,
            outer_trace_recorded=outer_trace_recorded,
        )
    return agent_run_failure_closure_payload_for_initiator(
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
        initiator=profile.initiator,
        agent_provider_id=profile.agent_provider_id,
        agent_provider_plugin_id=profile.agent_provider_plugin_id,
        model_provider_id=profile.model_provider_id,
        model_provider_plugin_id=profile.model_provider_plugin_id,
        selected_model_id=profile.selected_model_id,
        binding_digest=profile.binding_digest,
        agent_authority_scope_digest=profile.agent_authority_scope_digest,
        model_authority_scope_digest=profile.model_authority_scope_digest,
        failure_reason_code=failure_reason_code,
        model_intent_recorded=model_intent_recorded,
        model_relation_recorded=model_relation_recorded,
        outer_trace_recorded=outer_trace_recorded,
        execution_profile=profile.execution_profile,
    )


def relation_participants_from_attempt(
    *,
    lifecycle: AgentRunLifecycle,
    attempt: AgentRunBoundModelAttemptResult,
):
    captured = captured_child_facts_from_attempt(attempt)
    if captured is None:
        raise ValueError("bound model attempt facts are incomplete.")
    return agent_run_model_relation_participants_from_captured(
        move_id=lifecycle.move_id,
        captured=captured,
    )


def require_closure_eligible_running_facts(
    *,
    runtime: RuntimeStore,
    events: AgentRunEventReader,
    relations: AgentRunRelationReader,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
) -> tuple[AgentRunFactValidationResult, bool]:
    facts, eligibility = _require_closure_eligible_running_facts(
        runtime=runtime,
        events=events,
        relations=relations,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
    )
    return facts, eligibility.child_provenance_invalid


def _require_closure_eligible_running_facts_for_terminalization_profile(
    *,
    profile: _AgentRunTerminalizationProfile,
    runtime: RuntimeStore,
    events: AgentRunEventReader,
    relations: AgentRunRelationReader,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
) -> tuple[AgentRunFactValidationResult, AgentRunTerminalEligibility]:
    if profile.model_only_prepared is not None:
        facts, child_provenance_invalid = require_closure_eligible_running_facts(
            runtime=runtime,
            events=events,
            relations=relations,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
        )
        return facts, AgentRunTerminalEligibility(
            state="eligible",
            child_provenance_invalid=child_provenance_invalid,
        )
    return _require_closure_eligible_running_facts(
        runtime=runtime,
        events=events,
        relations=relations,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
    )


def _require_closure_eligible_running_facts(
    *,
    runtime: RuntimeStore,
    events: AgentRunEventReader,
    relations: AgentRunRelationReader,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
) -> tuple[AgentRunFactValidationResult, AgentRunTerminalEligibility]:
    identity = lifecycle_identity(
        lifecycle=lifecycle, agent_run_invocation_id=agent_run_invocation_id
    )
    facts = validate_agent_run_running_prefix(
        runtime=runtime,
        events=events,
        relations=relations,
        job_id=lifecycle.job_id,
        locator=identity,
    )
    eligibility = classify_agent_run_terminal_eligibility(
        facts,
        identity=identity,
    )
    if eligibility.state == "structural_invalid":
        raise _StructuralAgentFactInvalid(LIFECYCLE_INVALID_REASON)
    if eligibility.state != "eligible":
        raise RuntimeError("agent run facts are unavailable for terminalization.")
    return facts, eligibility


def require_relation_targets_unused(
    *,
    relations: AgentRunRelationReader,
    participants: Any,
) -> None:
    try:
        require_agent_run_relation_targets_unused(
            relations,
            participants=participants,
        )
    except AgentRunRelationTargetAlreadyUsed as exc:
        raise _StructuralAgentFactInvalid("agent run relation target is already used.") from exc
