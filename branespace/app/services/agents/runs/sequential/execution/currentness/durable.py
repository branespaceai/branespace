"""Fresh SQLite lineage inspection for one sequential execution custody."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    SequentialAgentSessionCurrentnessPhase,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    MoveState,
    Run,
    RunState,
)

from .contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionCurrentnessResult,
    SequentialExecutionLifecycleCurrentnessPhase,
)

_LIVE_DELEGATION_STATES = frozenset(
    {
        SequentialRunDelegationState.ACTIVE,
        SequentialRunDelegationState.EXHAUSTED,
        SequentialRunDelegationState.EXPIRED,
    }
)


def _inspect_callback_durable_currentness(
    *,
    app_home: Path,
    captured_job: Job,
    captured_run: Run,
    captured_delegation: SequentialRunDelegation,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    phase: SequentialAgentSessionCurrentnessPhase,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
    role: SequentialMoveRole,
    callback_ordinal: int,
    move_id: str | None,
) -> SequentialExecutionCurrentnessResult:
    try:
        if (
            type(phase) is not SequentialAgentSessionCurrentnessPhase
            or type(role) is not SequentialMoveRole
            or type(callback_ordinal) is not int
            or callback_ordinal < 1
            or type(job) is not Job
            or type(run) is not Run
            or type(delegation) is not SequentialRunDelegation
            or job.state is not JobState.RUNNING
            or run.state is not RunState.RUNNING
            or delegation.state not in _LIVE_DELEGATION_STATES
            or (phase is SequentialAgentSessionCurrentnessPhase.ADMISSION and move_id is not None)
            or (
                phase is not SequentialAgentSessionCurrentnessPhase.ADMISSION
                and (type(move_id) is not str or not move_id)
            )
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        if not _lineage_matches(
            captured_job=captured_job,
            captured_run=captured_run,
            captured_delegation=captured_delegation,
            binding=binding,
            authority_scope=authority_scope,
            job=job,
            run=run,
            delegation=delegation,
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            delegations = SQLiteSequentialRunDelegationStore(connection)
            durable_job = runtime.get_job(job.id)
            durable_run = runtime.get_run(run.id)
            durable_delegation = delegations.get(delegation.delegation_id)
            if durable_job != job or durable_run != run or durable_delegation != delegation:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            if phase is not SequentialAgentSessionCurrentnessPhase.ADMISSION:
                assert move_id is not None
                move = runtime.get_move(move_id)
                if (
                    move is None
                    or move.run_id != run.id
                    or move.sequence != callback_ordinal
                    or move.move_type != role.move_type
                    or move.state not in {MoveState.COMPLETED, MoveState.FAILED}
                ):
                    return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
    except Exception:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
    return SEQUENTIAL_EXECUTION_CURRENT


def _inspect_model_effect_durable_currentness(
    *,
    app_home: Path,
    captured_job: Job,
    captured_run: Run,
    captured_delegation: SequentialRunDelegation,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    run_id: str,
    move_id: str,
    callback_ordinal: int,
) -> SequentialExecutionCurrentnessResult:
    return _inspect_effect_durable_currentness(
        app_home=app_home,
        captured_job=captured_job,
        captured_run=captured_run,
        captured_delegation=captured_delegation,
        binding=binding,
        authority_scope=authority_scope,
        role=SequentialMoveRole.MODEL_INFERENCE,
        run_id=run_id,
        move_id=move_id,
        callback_ordinal=callback_ordinal,
    )


def _inspect_native_tool_effect_durable_currentness(
    *,
    app_home: Path,
    captured_job: Job,
    captured_run: Run,
    captured_delegation: SequentialRunDelegation,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    role: SequentialMoveRole,
    run_id: str,
    move_id: str,
    callback_ordinal: int,
) -> SequentialExecutionCurrentnessResult:
    if role not in {SequentialMoveRole.IMAGE_GENERATION, SequentialMoveRole.WEB_SEARCH}:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
    return _inspect_effect_durable_currentness(
        app_home=app_home,
        captured_job=captured_job,
        captured_run=captured_run,
        captured_delegation=captured_delegation,
        binding=binding,
        authority_scope=authority_scope,
        role=role,
        run_id=run_id,
        move_id=move_id,
        callback_ordinal=callback_ordinal,
    )


def _inspect_effect_durable_currentness(
    *,
    app_home: Path,
    captured_job: Job,
    captured_run: Run,
    captured_delegation: SequentialRunDelegation,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    role: SequentialMoveRole,
    run_id: str,
    move_id: str,
    callback_ordinal: int,
) -> SequentialExecutionCurrentnessResult:
    try:
        if (
            type(run_id) is not str
            or type(move_id) is not str
            or type(callback_ordinal) is not int
            or callback_ordinal < 1
            or run_id != captured_run.id
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            delegations = SQLiteSequentialRunDelegationStore(connection)
            job = runtime.get_job(captured_job.id)
            run = runtime.get_run(run_id)
            delegation = delegations.get(captured_delegation.delegation_id)
            move = runtime.get_move(move_id)
            if (
                job is None
                or run is None
                or delegation is None
                or job.state is not JobState.RUNNING
                or run.state is not RunState.RUNNING
                or delegation.state not in _LIVE_DELEGATION_STATES
                or move is None
                or move.run_id != run_id
                or move.sequence != callback_ordinal
                or move.move_type != role.move_type
                or move.state is not MoveState.RUNNING
                or not _lineage_matches(
                    captured_job=captured_job,
                    captured_run=captured_run,
                    captured_delegation=captured_delegation,
                    binding=binding,
                    authority_scope=authority_scope,
                    job=job,
                    run=run,
                    delegation=delegation,
                )
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
    except Exception:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
    return SEQUENTIAL_EXECUTION_CURRENT


def _inspect_lifecycle_durable_currentness(
    *,
    app_home: Path,
    captured_job: Job,
    captured_run: Run,
    captured_delegation: SequentialRunDelegation,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    phase: SequentialExecutionLifecycleCurrentnessPhase,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
) -> SequentialExecutionCurrentnessResult:
    try:
        if (
            type(phase) is not SequentialExecutionLifecycleCurrentnessPhase
            or type(job) is not Job
            or type(run) is not Run
            or type(delegation) is not SequentialRunDelegation
            or not _phase_states_match(
                phase=phase,
                job=job,
                run=run,
                delegation=delegation,
            )
            or not _lineage_matches(
                captured_job=captured_job,
                captured_run=captured_run,
                captured_delegation=captured_delegation,
                binding=binding,
                authority_scope=authority_scope,
                job=job,
                run=run,
                delegation=delegation,
            )
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            delegations = SQLiteSequentialRunDelegationStore(connection)
            if (
                runtime.get_job(job.id) != job
                or runtime.get_run(run.id) != run
                or delegations.get(delegation.delegation_id) != delegation
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
    except Exception:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
    return SEQUENTIAL_EXECUTION_CURRENT


def _lineage_matches(
    *,
    captured_job: Job,
    captured_run: Run,
    captured_delegation: SequentialRunDelegation,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
) -> bool:
    try:
        metadata = validate_sequential_agent_run_job_metadata(job.payload)
        computer = binding.computer_binding
        scope = delegation.scope.payload
        binding_digest = binding.digest
        return (
            job.id == captured_job.id
            and job.job_type == SEQUENTIAL_AGENT_RUN_JOB_TYPE
            and job.payload == captured_job.payload
            and job.created_at == captured_job.created_at
            and run.id == captured_run.id
            and run.job_id == job.id
            and run.created_at == captured_run.created_at
            and delegation.scope == captured_delegation.scope
            and delegation.delegation_scope_digest == captured_delegation.delegation_scope_digest
            and metadata["binding"] == binding.payload
            and metadata["binding_digest"] == binding_digest
            and metadata["authority_scope_schema_id"] == authority_scope.payload["schema_id"]
            and metadata["authority_scope_digest"] == authority_scope.digest
            and metadata["delegation_id"] == delegation.delegation_id
            and metadata["delegation_scope_digest"] == delegation.delegation_scope_digest
            and metadata["plan_commitment"] == authority_scope.payload["plan_commitment"]
            and metadata["initiator"] == authority_scope.payload["initiator"]
            and authority_scope.payload["binding_digest"] == binding_digest
            and authority_scope.payload["computer_output_flow_id"]
            == binding.payload["computer_output_flow_id"]
            and scope["invocation_id"] == metadata["invocation_id"]
            and scope["job_id"] == job.id
            and scope["run_id"] == run.id
            and scope["agent_binding_digest"] == binding_digest
            and scope["computer_binding_digest"] == binding.computer_binding_digest
            and scope["physical_resource_lock_id"] == computer["physical_resource_lock_id"]
            and scope["principal_digest"] == computer["principal_digest"]
            and scope["policy_digest"] == computer["policy_digest"]
            and scope["limits_digest"] == computer["limits_digest"]
            and scope["plan_commitment"] == metadata["plan_commitment"]
            and scope["computer_output_flow_id"] == binding.payload["computer_output_flow_id"]
            and scope["command_origin"] == metadata["initiator"]["command_origin"]
        )
    except Exception:
        return False


def _phase_states_match(
    *,
    phase: SequentialExecutionLifecycleCurrentnessPhase,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
) -> bool:
    if phase is SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION:
        return (
            job.state is JobState.RUNNING
            and run.state is RunState.RUNNING
            and delegation.state in _LIVE_DELEGATION_STATES
        )
    if phase is SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION:
        return (
            job.state is JobState.RUNNING
            and run.state is RunState.RUNNING
            and delegation.state in _LIVE_DELEGATION_STATES | {SequentialRunDelegationState.REVOKED}
        )
    return (
        job.state in {JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED}
        and run.state.value == job.state.value
        and delegation.state is SequentialRunDelegationState.CLOSED
    )
