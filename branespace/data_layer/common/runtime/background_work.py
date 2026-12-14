"""Shared owner-linkage and early-Run provenance checks for server work snapshots."""

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
)
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.memory.revectorization_primitives import MEMORY_REVECTORIZE_JOB_TYPE
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.ports.substrate.notifications import BackgroundWorkSource
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_ADMITTED_TURN_PROFILES = frozenset(
    {
        AGENT_SESSION_EXECUTION_PROFILE,
        AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
        AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
        FUNCTION_TOOLS_PROFILE,
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
    }
)


def __init__(
    self,
    connection,
    transactions,
    *,
    turns,
    runtime,
    identities,
    conversations,
    memory_authorizations,
    relevance_projections,
    idempotency,
    delegations,
):
    self._connection, self._transactions = connection, transactions
    self._turns, self._runtime = turns, runtime
    self._identities, self._conversations = identities, conversations
    self._memory_authorizations = memory_authorizations
    self._relevance_projections = relevance_projections
    self._idempotency, self._delegations = idempotency, delegations


def validate_work_limit(limit):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Invalid work page limit.")


def require_work_owner(reader):
    for participant in (
        reader._turns,
        reader._runtime,
        reader._identities,
        reader._conversations,
        reader._memory_authorizations,
        reader._relevance_projections,
        reader._idempotency,
        reader._delegations,
    ):
        if participant._connection is not reader._connection:
            raise TransactionScopeError("Work reader belongs to another session.")
    identity = reader._identities.read()
    if identity is None:
        raise ValueError("Native work inspection requires its local owner.")
    return identity


def collect_work_sources(reader, rows, *, limit, identity, authority_scope):
    principal = PrincipalScope(identity.principal_id, identity.private_space_id)
    return tuple(reader._read_source(row, principal, authority_scope) for row in rows[:limit])


def _read_source(self, row, principal, authority_scope):
    turn = None if row["turn_id"] is None else self._turns.get(row["turn_id"])
    job = None if row["job_id"] is None else self._runtime.get_job(row["job_id"])
    if (row["turn_id"] is not None and turn is None) or (row["job_id"] is not None and job is None):
        raise ValueError("Work owner evidence is missing.")
    run_id = None if turn is None else turn.run_id
    if turn is not None:
        if self._conversations.get_private_session(turn.conversation_id, principal) is None:
            raise ValueError("Work conversation authority is unavailable.")
        if turn.execution_profile not in _ADMITTED_TURN_PROFILES:
            raise ValueError("Native work owner profile is unavailable.")
        if turn.job_id is None and job is not None:
            run_id = self._read_early_run(turn, job, authority_scope)
        elif turn.job_id != row["job_id"]:
            raise ValueError("Work owner linkage changed.")
        if turn.run_id is not None:
            run = self._runtime.get_run(turn.run_id)
            if job is None or run is None or run.job_id != job.id:
                raise ValueError("Work Run linkage is inconsistent.")
        if turn.move_id is not None:
            move = self._runtime.get_move(turn.move_id)
            if move is None or turn.run_id is None or move.run_id != turn.run_id:
                raise ValueError("Work Move linkage is inconsistent.")
    relevance = memory = None
    if job is not None and job.job_type == RELEVANCE_HOST_PROJECTION_JOB_TYPE:
        relevance = self._relevance_projections.get(job.id)
        if relevance is None or turn is not None:
            raise ValueError("Index work owner evidence is missing or inconsistent.")
    if job is not None and job.job_type == MEMORY_REVECTORIZE_JOB_TYPE:
        memory = self._memory_authorizations.get(job.id)
        if memory is None or turn is not None:
            raise ValueError("Memory work owner evidence is missing or inconsistent.")
    return BackgroundWorkSource(
        row["item_key"], row["created_at"], turn, job, relevance, memory, run_id
    )


def _read_early_run(self, turn, job, authority_scope):
    """Validate the command owner's exact pre-settlement link on this snapshot."""
    metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    dispatch = self._idempotency.get(
        scope=CommandIdempotencyScope(
            command_name="kernel.agent_runs.invoke",
            command_origin="local.http",
            authority_scope=authority_scope,
            profile_namespace=AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        ),
        idempotency_key=f"conversation-turn-{turn.turn_id}",
    )
    delegation = self._delegations.get(metadata["delegation_id"])
    if (
        dispatch is None
        or dispatch.invocation_id != metadata["invocation_id"]
        or job.job_type != "agent.run.v1"
        or turn.command_origin != "local.http"
        or turn.claimed_generation_id is None
        or turn.execution_profile != metadata["execution_profile"]
        or delegation is None
        or delegation.delegation_scope_digest != metadata["delegation_scope_digest"]
        or any(
            delegation.scope.payload[key] != value
            for key, value in {
                "job_id": job.id,
                "invocation_id": metadata["invocation_id"],
                "authority_scope": authority_scope,
                "command_origin": turn.command_origin,
                "agent_binding_digest": metadata["binding_digest"],
                "plan_commitment": metadata["plan_commitment"],
            }.items()
        )
        or metadata["initiator"]["command_origin"] != turn.command_origin
    ):
        raise ValueError("Early Agent work linkage is unavailable.")
    for field in (
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
    ):
        if metadata["binding"][field] != getattr(turn.selection, field):
            raise ValueError("Early Agent work selection is inconsistent.")
    run = self._runtime.get_run(delegation.scope.payload["run_id"])
    if run is None or run.job_id != job.id or (turn.run_id is not None and turn.run_id != run.id):
        raise ValueError("Early Agent work Run is inconsistent.")
    return run.id
