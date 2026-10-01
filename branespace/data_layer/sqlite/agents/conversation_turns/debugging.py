"""Bounded, read-only metadata candidates for the local Agent debugger."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.conversation_turns.work import (
    read_early_sequential_turn_run,
)
from branespace.data_layer.sqlite.agents.delegations.inspection import _events_for_json_identity
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore, move_from_row
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.presets.composition_presets import validate_preset_id
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnRecord
from branespace.kernel.domain.extensions.runtime import Job, Move, Run
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id

MAX_DEBUG_RUNS = 20
MAX_DEBUG_MOVES = 256

# Candidate selection mirrors the existing conversation work owner. Its exact
# typed readback below proves the early link before any metadata is projected.
_PROFILE_RUNS = """SELECT t.turn_id, COALESCE(t.job_id, d.job_id) AS job_id,
    COALESCE(t.run_id, d.run_id) AS run_id FROM conversation_agent_turns t
    LEFT JOIN command_idempotency i ON t.job_id IS NULL
        AND t.command_origin = 'local.http' AND t.state != 'queued'
        AND i.idempotency_key = 'conversation-turn-' || t.turn_id
        AND i.command_name = 'kernel.agent_runs.invoke' AND i.command_origin = 'local.http'
        AND i.authority_scope = :authority_scope
        AND i.profile_namespace = 'agent.run.sequential.trusted_host.v1'
        AND i.caller_plugin_id = '' AND i.capability_name = '' AND i.requested_provider_id = ''
    LEFT JOIN agent_run_sequential_delegations d ON d.invocation_id = i.invocation_id
"""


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


def recent_profile_turn_ids(connection, *, preset_id, authority_scope, limit=MAX_DEBUG_RUNS):
    validate_preset_id(preset_id)
    if type(limit) is not int or not 1 <= limit <= MAX_DEBUG_RUNS:
        raise ValueError("agent_debug_history_limit_invalid")
    if not connection.in_transaction:
        raise ValueError("agent_debug_history_snapshot_required")
    rows = connection.execute(
        _PROFILE_RUNS
        + """WHERE t.preset_id = :preset_id
            AND COALESCE(t.job_id, d.job_id) IS NOT NULL
            AND COALESCE(t.run_id, d.run_id) IS NOT NULL
            ORDER BY t.accepted_event_sequence DESC LIMIT :limit""",
        {"preset_id": preset_id, "authority_scope": authority_scope, "limit": limit},
    ).fetchall()
    return tuple(row["turn_id"] for row in rows)


def profile_run_facts(connection, *, preset_id, turn_id, authority_scope, selection_event_type):
    validate_preset_id(preset_id)
    require_correlation_id(turn_id)
    if not connection.in_transaction:
        raise ValueError("agent_debug_history_snapshot_required")
    rows = connection.execute(
        _PROFILE_RUNS + "WHERE t.preset_id = :preset_id AND t.turn_id = :turn_id LIMIT 2",
        {"preset_id": preset_id, "turn_id": turn_id, "authority_scope": authority_scope},
    ).fetchall()
    if len(rows) != 1:
        raise ValueError("agent_debug_history_join_invalid")
    return _facts(connection, rows[0], selection_event_type, authority_scope)


def profile_model_round_facts(
    connection, *, preset_id, move_id, authority_scope, selection_event_type
):
    validate_preset_id(preset_id)
    require_correlation_id(move_id)
    if not connection.in_transaction:
        raise ValueError("agent_debug_history_snapshot_required")
    rows = connection.execute(
        _PROFILE_RUNS
        + """JOIN moves m ON m.run_id = COALESCE(t.run_id, d.run_id)
           WHERE t.preset_id = :preset_id AND m.id = :move_id LIMIT 2""",
        {"preset_id": preset_id, "move_id": move_id, "authority_scope": authority_scope},
    ).fetchall()
    if len(rows) > 1:
        raise ValueError("agent_debug_history_join_invalid")
    return None if not rows else _facts(connection, rows[0], selection_event_type, authority_scope)


def _facts(connection, candidate, selection_event_type, authority_scope):
    turn = SQLiteAgentSessionTurnStore(connection).get(candidate["turn_id"])
    runtime, events = SQLiteRuntimeStore(connection), SQLiteEventStore(connection)
    if turn is None:
        raise ValueError("agent_debug_history_join_invalid")
    job, run = runtime.get_job(candidate["job_id"]), runtime.get_run(candidate["run_id"])
    accepted, latest = (
        events.get_event(turn.accepted_event_id),
        events.get_event(turn.latest_event_id),
    )
    if job is None or run is None or run.job_id != job.id or accepted is None or latest is None:
        raise ValueError("agent_debug_history_join_invalid")
    early = turn.job_id is None
    if (
        early
        and read_early_sequential_turn_run(
            connection,
            turn=turn,
            job=job,
            authority_scope=authority_scope,
        )
        != run.id
    ):
        raise ValueError("agent_debug_history_join_invalid")
    rows = connection.execute(
        """SELECT id, run_id, sequence, move_type, state, payload_json, created_at, updated_at
           FROM moves WHERE run_id = ? ORDER BY sequence LIMIT ?""",
        (run.id, MAX_DEBUG_MOVES),
    ).fetchall()
    moves = tuple(move_from_row(row) for row in rows)
    selections = tuple(
        _events_for_json_identity(
            connection,
            event_types=(selection_event_type,),
            json_field="move_id",
            value=move.id,
            limit=2,
        )
        if move.move_type == "agent.run.model_inference.v1"
        else ()
        for move in moves
    )
    count = connection.execute("SELECT COUNT(*) FROM moves WHERE run_id = ?", (run.id,)).fetchone()[
        0
    ]
    return ProfileRunFacts(turn, accepted, latest, job, run, moves, selections, count, early)
