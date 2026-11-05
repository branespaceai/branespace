from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.services.governance.permissions.storage import permission_storage_scope
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_facts import (
    agent_run_memory_aware_job_metadata_payload,
    agent_run_memory_aware_move_metadata_payload,
    parse_agent_run_memory_aware_job_metadata_payload,
    parse_agent_run_memory_aware_move_metadata_payload,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_job_metadata_payload_for_initiator,
    agent_run_move_metadata_payload,
    parse_agent_run_job_metadata_payload,
    parse_agent_run_move_metadata_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_JOB_TYPE,
    AGENT_RUN_MOVE_TYPE,
    AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.extensions.runtime import RuntimeCommands
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)

INITIALIZATION_UNAVAILABLE_REASON = "agent lifecycle initialization unavailable."
INITIALIZATION_OUTCOME_UNKNOWN_REASON = "agent lifecycle initialization outcome unknown."


@dataclass(frozen=True, slots=True)
class AgentRunLifecycle:
    job_id: str
    run_id: str
    move_id: str


@dataclass(frozen=True, slots=True)
class AgentRunInitializationResult:
    state: str
    reason: str
    lifecycle: AgentRunLifecycle | None


def initialize_agent_run_lifecycle(
    *,
    app_home: Path,
    agent_run_invocation_id: str,
    caller_plugin_id: str | None,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    selected_model_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    model_authority_scope_digest: str,
    initiator: AgentRunInitiator | None = None,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    storage_provider=None,
) -> AgentRunInitializationResult:
    resolved_initiator = _resolve_initiator(
        initiator=initiator,
        caller_plugin_id=caller_plugin_id,
    )
    try:
        job_payload = agent_run_job_metadata_payload_for_initiator(
            agent_run_invocation_id=agent_run_invocation_id,
            initiator=resolved_initiator,
            agent_provider_id=agent_provider_id,
            agent_provider_plugin_id=agent_provider_plugin_id,
            binding_digest=binding_digest,
            agent_authority_scope_digest=agent_authority_scope_digest,
            execution_profile=execution_profile,
        )
        move_payload = agent_run_move_metadata_payload(
            agent_run_invocation_id=agent_run_invocation_id,
            agent_provider_id=agent_provider_id,
            agent_provider_plugin_id=agent_provider_plugin_id,
            model_provider_id=model_provider_id,
            model_provider_plugin_id=model_provider_plugin_id,
            selected_model_id=selected_model_id,
            binding_digest=binding_digest,
            model_authority_scope_digest=model_authority_scope_digest,
            execution_profile=execution_profile,
        )
    except Exception:
        return AgentRunInitializationResult(
            state="unavailable",
            reason=INITIALIZATION_UNAVAILABLE_REASON,
            lifecycle=None,
        )
    return _initialize_agent_run_lifecycle_with_payloads(
        app_home=app_home,
        job_payload=job_payload,
        move_payload=move_payload,
        storage_provider=storage_provider,
    )


def initialize_memory_aware_agent_run_lifecycle(
    *,
    app_home: Path,
    agent_run_invocation_id: str,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    storage_provider=None,
) -> AgentRunInitializationResult:
    """Initialize the exact Memory-aware single-Move lifecycle."""
    try:
        job_payload = agent_run_memory_aware_job_metadata_payload(
            agent_run_invocation_id=agent_run_invocation_id,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
        )
        move_payload = agent_run_memory_aware_move_metadata_payload(
            agent_run_invocation_id=agent_run_invocation_id,
            binding=binding,
            authority_scope=authority_scope,
        )
    except Exception:
        return AgentRunInitializationResult(
            state="unavailable",
            reason=INITIALIZATION_UNAVAILABLE_REASON,
            lifecycle=None,
        )
    return _initialize_agent_run_lifecycle_with_payloads(
        app_home=app_home,
        job_payload=job_payload,
        move_payload=move_payload,
        storage_provider=storage_provider,
    )


@dataclass(slots=True)
class AgentRunLifecycleAllocation:
    """Allocated identifiers retained if the caller's commit/rollback is unknown."""

    job: Job | None = None
    run: Run | None = None
    move: Move | None = None

    @property
    def lifecycle(self) -> AgentRunLifecycle | None:
        return lifecycle_from_allocated(job=self.job, run=self.run, move=self.move)


def initialize_agent_run_lifecycle_in_current_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    job_payload: Mapping[str, Any],
    move_payload: Mapping[str, Any],
    allocation: AgentRunLifecycleAllocation | None = None,
) -> AgentRunLifecycle:
    """Stage existing canonical lifecycle facts; the caller owns commit and admission.

    An allocated lifecycle is not a committed result. Exceptions must escape the
    caller's transaction; this phase never commits, retries or invokes a provider.
    """
    session.require_participants(scope)
    allocation = AgentRunLifecycleAllocation() if allocation is None else allocation
    if any(value is not None for value in (allocation.job, allocation.run, allocation.move)):
        raise ValueError("agent lifecycle allocation was already used.")
    job_payload, move_payload, actor_id, provider_id = _validate_agent_run_lifecycle_payload_pair(
        job_payload, move_payload
    )
    service = session.runtime_commands
    allocation.job = service.create_job_in_current_transaction(
        scope=scope, job_type=AGENT_RUN_JOB_TYPE, payload=job_payload, actor_id=actor_id
    )
    service.transition_job_in_current_transaction(
        scope=scope, job_id=allocation.job.id, state=JobState.RUNNING, actor_id=actor_id
    )
    allocation.run = service.create_run_in_current_transaction(
        scope=scope, job_id=allocation.job.id, actor_id=provider_id
    )
    service.transition_run_in_current_transaction(
        scope=scope, run_id=allocation.run.id, state=RunState.RUNNING, actor_id=provider_id
    )
    allocation.move = service.create_move_in_current_transaction(
        scope=scope,
        run_id=allocation.run.id,
        move_type=AGENT_RUN_MOVE_TYPE,
        payload=move_payload,
        actor_id=provider_id,
    )
    service.transition_move_in_current_transaction(
        scope=scope, move_id=allocation.move.id, state=MoveState.RUNNING, actor_id=provider_id
    )
    session.require_participants(scope)
    assert allocation.lifecycle is not None
    return allocation.lifecycle


def _initialize_agent_run_lifecycle_with_payloads(
    *,
    app_home: Path,
    job_payload: Mapping[str, Any],
    move_payload: Mapping[str, Any],
    storage_provider=None,
) -> AgentRunInitializationResult:
    """Selected storage composition around the caller-owned canonical phase."""
    allocation = AgentRunLifecycleAllocation()
    committed = False
    try:
        with (
            permission_storage_scope(
                app_home, storage_provider, preserve_result=lambda: committed
            ) as provider,
            provider.phase_session() as owner,
        ):
            with owner.admitted_transaction() as (session, scope, _):
                initialize_agent_run_lifecycle_in_current_transaction(
                    session=session,
                    scope=scope,
                    job_payload=job_payload,
                    move_payload=move_payload,
                    allocation=allocation,
                )
            committed = True
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is None or cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("Lifecycle cleanup is unconfirmed.")
    except TransactionOutcomeUnknownError:
        return AgentRunInitializationResult(
            state="outcome_unknown",
            reason=INITIALIZATION_OUTCOME_UNKNOWN_REASON,
            lifecycle=allocation.lifecycle,
        )
    except Exception:
        if committed:
            return AgentRunInitializationResult(
                state="outcome_unknown",
                reason=INITIALIZATION_OUTCOME_UNKNOWN_REASON,
                lifecycle=allocation.lifecycle,
            )
        return AgentRunInitializationResult(
            state="unavailable", reason=INITIALIZATION_UNAVAILABLE_REASON, lifecycle=None
        )
    return AgentRunInitializationResult(
        state="initialized", reason="agent lifecycle initialized.", lifecycle=allocation.lifecycle
    )


def _validate_agent_run_lifecycle_payload_pair(
    job_payload: Any,
    move_payload: Any,
) -> tuple[Mapping[str, Any], Mapping[str, Any], str, str]:
    if not isinstance(job_payload, Mapping):
        raise ValueError("agent Job payload is invalid.")
    execution_profile = job_payload.get("execution_profile")
    if execution_profile in AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES:
        parsed_job = parse_agent_run_job_metadata_payload(job_payload)
        parsed_move = parse_agent_run_move_metadata_payload(move_payload)
    elif execution_profile == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE:
        parsed_job = parse_agent_run_memory_aware_job_metadata_payload(job_payload)
        parsed_move = parse_agent_run_memory_aware_move_metadata_payload(move_payload)
    else:
        raise ValueError("agent execution profile is unsupported.")
    for field_name in (
        "agent_run_invocation_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
    ):
        if parsed_job[field_name] != parsed_move[field_name]:
            raise ValueError("agent lifecycle payload lineage is inconsistent.")
    if "initiator" in parsed_job:
        initiator_actor_id = AgentRunInitiator.from_payload(parsed_job["initiator"]).actor_id
    else:
        initiator_actor_id = parsed_job["caller_plugin_id"]
    return (
        parsed_job,
        parsed_move,
        initiator_actor_id,
        parsed_job["agent_provider_plugin_id"],
    )


def transition_agent_run_lifecycle_in_current_transaction(
    *,
    service: RuntimeCommands,
    scope: TransactionScope,
    lifecycle: AgentRunLifecycle,
    terminal_state: str,
    caller_plugin_id: str | None,
    agent_provider_plugin_id: str,
    initiator: AgentRunInitiator | None = None,
) -> tuple[Move, Run, Job]:
    resolved_initiator = _resolve_initiator(
        initiator=initiator,
        caller_plugin_id=caller_plugin_id,
    )
    if terminal_state == "completed":
        move_state = MoveState.COMPLETED
        run_state = RunState.COMPLETED
        job_state = JobState.COMPLETED
    elif terminal_state == "failed":
        move_state = MoveState.FAILED
        run_state = RunState.FAILED
        job_state = JobState.FAILED
    else:
        raise ValueError("terminal_state is unsupported.")

    move = service.transition_move_in_current_transaction(
        scope=scope,
        move_id=lifecycle.move_id,
        state=move_state,
        actor_id=agent_provider_plugin_id,
    )
    run = service.transition_run_in_current_transaction(
        scope=scope,
        run_id=lifecycle.run_id,
        state=run_state,
        actor_id=agent_provider_plugin_id,
    )
    job = service.transition_job_in_current_transaction(
        scope=scope,
        job_id=lifecycle.job_id,
        state=job_state,
        actor_id=resolved_initiator.actor_id,
    )
    return move, run, job


def _resolve_initiator(
    *,
    initiator: AgentRunInitiator | None,
    caller_plugin_id: str | None,
) -> AgentRunInitiator:
    if initiator is None:
        if caller_plugin_id is None:
            raise ValueError("agent run initiator is required.")
        return AgentRunInitiator.for_plugin(caller_plugin_id)
    if not isinstance(initiator, AgentRunInitiator):
        raise TypeError("initiator must be an AgentRunInitiator.")
    if caller_plugin_id != initiator.caller_plugin_id:
        raise ValueError("caller_plugin_id does not match initiator.")
    return initiator


def lifecycle_from_allocated(
    *,
    job: Job | None,
    run: Run | None,
    move: Move | None,
) -> AgentRunLifecycle | None:
    if job is None or run is None or move is None:
        return None
    return AgentRunLifecycle(job_id=job.id, run_id=run.id, move_id=move.id)
