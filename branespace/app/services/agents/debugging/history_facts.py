"""Compose scoped debugger metadata from one selected persistence snapshot."""

from dataclasses import dataclass

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
)
from branespace.kernel.domain.extensions.runtime import Job, Move, Run
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.extensions.runtime import read_job_and_run


@dataclass(frozen=True, slots=True, repr=False)
class ProfileRunFacts:
    turn: AgentSessionTurnRecord
    accepted: Event
    latest: Event
    job: Job
    run: Run
    moves: tuple[Move, ...]
    selections: tuple[tuple[Event, ...], ...]
    move_count: int
    early_link: bool


def profile_run_facts(storage, link, *, authority_scope, selection_event_type, move_limit):
    storage.require_coherent_read()
    turn = storage.turns.get(link.turn_id)
    identity = storage.local_identity.read()
    if (
        turn is None
        or identity is None
        or turn.command_origin not in {"local.cli", "local.http", "remote.channel"}
    ):
        raise ValueError("agent_debug_history_scope_invalid")
    principal = PrincipalScope(identity.principal_id, identity.private_space_id)
    storage.ownership.require_private_scope(principal)
    if storage.ownership.get_owned(turn.conversation_id, principal) is None:
        raise ValueError("agent_debug_history_scope_invalid")
    job, run = read_job_and_run(storage.runtime, link.job_id, link.run_id)
    accepted, latest = (
        storage.events.get_event(turn.accepted_event_id),
        storage.events.get_event(turn.latest_event_id),
    )
    if job is None or run is None or run.job_id != job.id or accepted is None or latest is None:
        raise ValueError("agent_debug_history_join_invalid")
    early = turn.job_id is None
    if early:
        require_early_profile_link(storage, turn, job, run, authority_scope)
    elif (turn.job_id, turn.run_id) != (job.id, run.id):
        raise ValueError("agent_debug_history_join_invalid")
    moves = _moves(storage.runtime, run.id, move_limit)
    selections = tuple(
        storage.events.list_events_by_type(
            event_types=(selection_event_type,), move_id=move.id, limit=2
        )
        if move.move_type == "agent.run.model_inference.v1"
        else ()
        for move in moves
    )
    count = storage.runtime.count_moves_for_run(run_id=run.id)
    if type(count) is not int or not len(moves) <= count < 2**63:
        raise ValueError("agent_debug_history_count_invalid")
    return ProfileRunFacts(turn, accepted, latest, job, run, moves, selections, count, early)


def _moves(runtime, run_id, limit):
    if type(limit) is not int or not 1 <= limit <= 256:
        raise ValueError("agent_debug_history_limit_invalid")
    moves = []
    while len(moves) < limit:
        size = min(100, limit - len(moves))
        chunk = runtime.read_moves_for_run(run_id=run_id, after_sequence=len(moves), limit=size)
        if len(chunk) > size:
            raise ValueError("agent_debug_history_limit_exceeded")
        if not chunk:
            break
        for move in chunk:
            if move.run_id != run_id or move.sequence != len(moves) + 1:
                raise ValueError("agent_debug_history_prefix_invalid")
            moves.append(move)
    return tuple(moves)


def require_early_profile_link(storage, turn, job, run, authority_scope):
    """Prove the existing HTTP command/delegation link before turn settlement."""
    metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    dispatch = storage.idempotency.get(
        scope=CommandIdempotencyScope(
            command_name="kernel.agent_runs.invoke",
            command_origin="local.http",
            authority_scope=authority_scope,
            profile_namespace=AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        ),
        idempotency_key=f"conversation-turn-{turn.turn_id}",
    )
    delegation = storage.sequential_delegations.get(metadata["delegation_id"])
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
                "run_id": run.id,
                "invocation_id": metadata["invocation_id"],
                "authority_scope": authority_scope,
                "command_origin": turn.command_origin,
                "agent_binding_digest": metadata["binding_digest"],
                "plan_commitment": metadata["plan_commitment"],
            }.items()
        )
        or metadata["initiator"]["command_origin"] != turn.command_origin
        or turn.run_id is not None
        and turn.run_id != run.id
        or any(
            metadata["binding"][field] != getattr(turn.selection, field)
            for field in (
                "agent_provider_id",
                "agent_provider_plugin_id",
                "model_provider_id",
                "model_provider_plugin_id",
                "model_id",
            )
        )
    ):
        raise ValueError("agent_debug_history_early_link_invalid")


def require_profile_lineage(turn, accepted, job, preset_id, metadata):
    fields = {
        "preset_id": preset_id,
        "preset_revision": turn.selection.preset_revision,
        "turn_id": turn.turn_id,
        "conversation_id": turn.conversation_id,
        "execution_profile": turn.execution_profile,
    }
    if (
        accepted is None
        or turn.selection.preset_id != preset_id
        or accepted.event_type != AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE
        or accepted.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or (accepted.id, accepted.sequence)
        != (turn.accepted_event_id, turn.accepted_event_sequence)
        or any(accepted.payload.get(key) != value for key, value in fields.items())
        or job.job_type != "agent.run.v1"
        or metadata["execution_profile"] != turn.execution_profile
    ):
        raise ValueError
    for key in (
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
    ):
        if accepted.payload.get(key) != getattr(turn.selection, key) or metadata["binding"][
            key
        ] != getattr(turn.selection, key):
            raise ValueError
