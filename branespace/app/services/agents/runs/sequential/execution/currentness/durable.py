"""Selected-storage lineage inspection for one sequential execution custody."""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import dataclass

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStoragePhase
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    SequentialAgentSessionCurrentnessPhase,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationScope,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.ports.extensions.runtime import read_job_and_run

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


@contextmanager
def _currentness_snapshot(storage_provider, expected_history, *, storage_phase):
    if type(storage_phase) is not RunStoragePhase:
        raise TypeError("Sequential currentness requires its operation's storage phase.")
    owner = storage_phase.owner
    if owner.provider is not storage_provider or owner.history != expected_history:
        raise TypeError("Sequential currentness storage phase belongs to another selection.")
    owner.require_phase(storage_phase)
    yield storage_phase.session


def _inspect_callback_durable_currentness(
    *,
    lineage,
    storage_provider,
    expected_history,
    storage_phase,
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
        if not lineage.matches(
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
        with _currentness_snapshot(
            storage_provider, expected_history, storage_phase=storage_phase
        ) as storage:
            runtime = storage.runtime
            delegations = storage.sequential_delegations
            durable_job, durable_run = read_job_and_run(runtime, job.id, run.id)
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
    lineage,
    storage_provider,
    expected_history,
    storage_phase,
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
        lineage=lineage,
        storage_provider=storage_provider,
        expected_history=expected_history,
        storage_phase=storage_phase,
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
    lineage,
    storage_provider,
    expected_history,
    storage_phase,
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
        lineage=lineage,
        storage_provider=storage_provider,
        expected_history=expected_history,
        storage_phase=storage_phase,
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
    lineage,
    storage_provider,
    expected_history,
    storage_phase,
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
        with _currentness_snapshot(
            storage_provider, expected_history, storage_phase=storage_phase
        ) as storage:
            runtime = storage.runtime
            delegations = storage.sequential_delegations
            job, run = read_job_and_run(runtime, captured_job.id, run_id)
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
                or not lineage.matches(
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
    lineage,
    storage_provider,
    expected_history,
    storage_phase,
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
            or not lineage.matches(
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
        with _currentness_snapshot(
            storage_provider, expected_history, storage_phase=storage_phase
        ) as storage:
            runtime = storage.runtime
            delegations = storage.sequential_delegations
            if phase is SequentialExecutionLifecycleCurrentnessPhase.INITIALIZATION and (
                delegation.active_operation_id is not None or runtime.list_moves_for_run(run.id)
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            if (
                runtime.get_job(job.id) != job
                or runtime.get_run(run.id) != run
                or delegations.get(delegation.delegation_id) != delegation
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
    except Exception:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
    return SEQUENTIAL_EXECUTION_CURRENT


@dataclass(frozen=True, slots=True, init=False, repr=False)
class SequentialRunLineage:
    """Validated fixed Run coordinates, never a current authority decision.

    Capture owned bytes once. Every use still compares both the current records
    and the owner's captured DTOs, including mutable nested array backing. State,
    grants, revision monotonicity and effect admission remain with their callers.
    """

    _encoded: bytes

    def __init__(self, job, run, delegation, binding, authority_scope):
        encoded = _lineage_bytes(
            job=job,
            run=run,
            delegation=delegation,
            binding=binding,
            authority_scope=authority_scope,
        )
        # Validate the same private snapshot retained below, without rereading
        # caller containers during the joins or retaining any mutable DTO.
        value = json.loads(encoded)
        metadata = validate_sequential_agent_run_job_metadata(value["job"]["payload"])
        binding = SequentialAgentRunBinding(value["binding"])
        authority_scope = SequentialAgentRunAuthorityScope(value["authority_scope"])
        delegated = SequentialRunDelegationScope(value["delegation"]["scope"])
        computer, scope = binding.computer_binding, delegated.payload
        binding_digest = binding.digest
        if not (
            value["job"]["job_type"] == SEQUENTIAL_AGENT_RUN_JOB_TYPE
            and value["run"]["job_id"] == value["job"]["id"]
            and value["delegation"]["digest"] == delegated.digest
            and metadata["binding"] == binding.payload
            and metadata["binding_digest"] == binding_digest
            and metadata["authority_scope_schema_id"] == authority_scope.payload["schema_id"]
            and metadata["authority_scope_digest"] == authority_scope.digest
            and metadata["delegation_id"] == delegated.delegation_id
            and metadata["delegation_scope_digest"] == value["delegation"]["digest"]
            and metadata["plan_commitment"] == authority_scope.payload["plan_commitment"]
            and metadata["initiator"] == authority_scope.payload["initiator"]
            and authority_scope.payload["binding_digest"] == binding_digest
            and authority_scope.payload["computer_output_flow_id"]
            == binding.payload["computer_output_flow_id"]
            and scope["invocation_id"] == metadata["invocation_id"]
            and scope["job_id"] == value["job"]["id"]
            and scope["run_id"] == value["run"]["id"]
            and scope["agent_binding_digest"] == binding_digest
            and scope["computer_binding_digest"] == binding.computer_binding_digest
            and scope["physical_resource_lock_id"] == computer["physical_resource_lock_id"]
            and scope["principal_digest"] == computer["principal_digest"]
            and scope["policy_digest"] == computer["policy_digest"]
            and scope["limits_digest"] == computer["limits_digest"]
            and scope["plan_commitment"] == metadata["plan_commitment"]
            and scope["computer_output_flow_id"] == binding.payload["computer_output_flow_id"]
            and scope["command_origin"] == metadata["initiator"]["command_origin"]
        ):
            raise ValueError("Sequential Run lineage is inconsistent.")
        object.__setattr__(self, "_encoded", encoded)

    def matches(
        self,
        *,
        captured_job,
        captured_run,
        captured_delegation,
        binding,
        authority_scope,
        job,
        run,
        delegation,
    ):
        try:
            if (
                _lineage_bytes(
                    job=job,
                    run=run,
                    delegation=delegation,
                    binding=binding,
                    authority_scope=authority_scope,
                )
                != self._encoded
            ):
                return False
            if job is captured_job and run is captured_run and delegation is captured_delegation:
                return True
            return (
                _lineage_bytes(
                    job=captured_job,
                    run=captured_run,
                    delegation=captured_delegation,
                    binding=binding,
                    authority_scope=authority_scope,
                )
                == self._encoded
            )
        except Exception:
            return False


def _lineage_bytes(*, job, run, delegation, binding, authority_scope):
    if (
        type(job) is not Job
        or type(run) is not Run
        or type(delegation) is not SequentialRunDelegation
        or type(delegation.scope) is not SequentialRunDelegationScope
        or type(binding) is not SequentialAgentRunBinding
        or type(authority_scope) is not SequentialAgentRunAuthorityScope
    ):
        raise ValueError("Sequential Run lineage requires exact domain values.")
    return canonical_json_bytes(
        {
            "job": {
                "id": job.id,
                "job_type": job.job_type,
                "created_at": job.created_at,
                "payload": job.payload,
            },
            "run": {"id": run.id, "job_id": run.job_id, "created_at": run.created_at},
            "delegation": {
                "scope": delegation.scope.payload,
                "digest": delegation.delegation_scope_digest,
            },
            "binding": binding.payload,
            "authority_scope": authority_scope.payload,
        }
    )


def _phase_states_match(
    *,
    phase: SequentialExecutionLifecycleCurrentnessPhase,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
) -> bool:
    if phase in {
        SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION,
        SequentialExecutionLifecycleCurrentnessPhase.INITIALIZATION,
    }:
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
