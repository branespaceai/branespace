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
from branespace.kernel.ports.extensions.runtime import RuntimeAllocation, RuntimeCommands
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
    atomic_write_command,
)
from branespace.kernel.services.extensions.runtime.service import (
    finish_single_move,
    start_initial_move,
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
    rejection: tuple[str, str] | None = None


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
    http_preparation=None,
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
        http_preparation=http_preparation,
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
    intended: AgentRunLifecycle | None = None

    @property
    def lifecycle(self) -> AgentRunLifecycle | None:
        return lifecycle_from_allocated(job=self.job, run=self.run, move=self.move) or self.intended


def initialize_agent_run_lifecycle_in_current_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    job_payload: Mapping[str, Any],
    move_payload: Mapping[str, Any],
    allocation: AgentRunLifecycleAllocation | None = None,
    _running_rows: bool = False,
) -> AgentRunLifecycle:
    """Stage existing canonical lifecycle facts; the caller owns commit and admission.

    An allocated lifecycle is not a committed result. Exceptions must escape the
    caller's transaction; this phase never commits, retries or invokes a provider.
    """
    session.require_participants(scope)
    allocation = AgentRunLifecycleAllocation() if allocation is None else allocation
    if any(
        value is not None
        for value in (allocation.job, allocation.run, allocation.move, allocation.intended)
    ):
        raise ValueError("agent lifecycle allocation was already used.")
    job_payload, move_payload, actor_id, provider_id = _validate_agent_run_lifecycle_payload_pair(
        job_payload, move_payload
    )
    service = session.runtime_commands
    options = dict(
        scope=scope,
        job_type=AGENT_RUN_JOB_TYPE,
        job_payload=job_payload,
        move_type=AGENT_RUN_MOVE_TYPE,
        move_payload=move_payload,
        job_actor=actor_id,
        run_actor=provider_id,
    )
    start = getattr(type(service), "initialize_running_move", None)
    if _running_rows and start is not None:
        from uuid import uuid4

        identities = tuple(str(uuid4()) for _ in range(3))
        allocation.intended = AgentRunLifecycle(*identities)
        rows = start(service, identities, **options)
        if rows is not NotImplemented:
            allocation.job, allocation.run, allocation.move = rows
            session.require_participants(scope)
            return allocation.lifecycle
        allocation.intended = None
    staged = RuntimeAllocation()
    try:
        if (
            getattr(type(service), "initialize_first_move", None) is None
            or service.initialize_first_move(staged, **options) is NotImplemented
        ):
            start_initial_move(service, staged, **options)
    finally:
        allocation.job, allocation.run, allocation.move = staged.job, staged.run, staged.move
    session.require_participants(scope)
    assert allocation.lifecycle is not None
    return allocation.lifecycle


def _initialize_agent_run_lifecycle_with_payloads(
    *,
    app_home: Path,
    job_payload: Mapping[str, Any],
    move_payload: Mapping[str, Any],
    storage_provider=None,
    http_preparation=None,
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
            from branespace.app.runtime.storage.selection import preparation_admission

            from .invocation import admitted_http_binding

            admission = (
                owner.admitted_transaction()
                if http_preparation is None
                else preparation_admission(
                    provider,
                    owner,
                    writer=True,
                    runtime_hint=http_preparation.runtime_loading_result._publication_metadata.cursor,
                )
            )
            with (
                admission as (session, scope, _),
                atomic_write_command(session.transactions, scope),
            ):
                rejection = (
                    None
                    if http_preparation is None
                    else admitted_http_binding(http_preparation, session, scope)
                )
                if rejection is None:
                    initialize_agent_run_lifecycle_in_current_transaction(
                        session=session,
                        scope=scope,
                        job_payload=job_payload,
                        move_payload=move_payload,
                        allocation=allocation,
                        _running_rows=True,
                    )
            committed = True
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is None or cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("Lifecycle cleanup is unconfirmed.")
        if rejection is not None:
            return AgentRunInitializationResult("rejected", rejection[1], None, rejection)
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
    expected_records=None,
    closing=None,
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

    options = dict(
        scope=scope,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
        move_state=move_state,
        run_state=run_state,
        job_state=job_state,
        job_actor=resolved_initiator.actor_id,
        run_actor=agent_provider_plugin_id,
    )
    if (
        closing is not None
        and expected_records is not None
        and getattr(type(service), "finish_validated_agent_run", None)
    ):
        result = service.finish_validated_agent_run(
            closing=closing, expected_records=expected_records, **options
        )
        if result is not NotImplemented:
            return result
    if (
        expected_records is not None
        and getattr(type(service), "finish_observed_single_move", None) is not None
    ):
        result = service.finish_observed_single_move(expected_records=expected_records, **options)
        if result is not NotImplemented:
            return result
    if getattr(type(service), "finish_single_move", None) is not None:
        result = service.finish_single_move(**options)
        if result is not NotImplemented:
            return result
    return finish_single_move(service, **options)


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
