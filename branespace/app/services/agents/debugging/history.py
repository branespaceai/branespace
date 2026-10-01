"""Validated, content-free Profile history; never reconstructs portable requests."""

from __future__ import annotations

from contextlib import closing

from branespace.app.services.agents.debugging.attribution import require_profile_lineage
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run_in_transaction,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspector,
)
from branespace.app.services.agents.runs.sequential.inspection.sqlite import (
    SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
    sequential_inspection_snapshot_from_sqlite_rows,
    validate_sequential_inspection_move_chunk,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.conversation_turns.debugging import (
    MAX_DEBUG_MOVES,
    profile_model_round_facts,
    profile_run_facts,
    recent_profile_turn_ids,
)
from branespace.data_layer.sqlite.agents.delegations.inspection import (
    SQLiteSequentialInspectionReader,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_EVENT_SOURCE
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    validate_agent_run_sequential_model_input_selection_payload,
    validate_agent_run_sequential_move_metadata_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible


class AgentDebugHistoryUnavailable(RuntimeError):
    """The durable metadata does not establish one coherent scoped history."""


def recent_profile_runs(home, preset_id, limit=20):
    try:
        home = resolve_home(home)
        with (
            closing(connect_readonly_database(database_path(home))) as connection,
            sqlite_read_snapshot(connection),
        ):
            turn_ids = recent_profile_turn_ids(
                connection,
                preset_id=preset_id,
                authority_scope=f"app_home:{home}",
                limit=limit,
            )
        results = []
        # Each Run is coherent. The overview does not claim one global instant;
        # release reader custody between Runs so writers can make progress.
        for turn_id in turn_ids:
            with (
                closing(connect_readonly_database(database_path(home))) as connection,
                sqlite_read_snapshot(connection),
            ):
                facts = profile_run_facts(
                    connection,
                    preset_id=preset_id,
                    turn_id=turn_id,
                    authority_scope=f"app_home:{home}",
                    selection_event_type=SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
                )
                results.append(_run(connection, home, preset_id, facts))
        return tuple(results)
    except Exception:
        raise AgentDebugHistoryUnavailable("agent_debug_history_unavailable") from None


def profile_model_round(home, preset_id, move_id):
    try:
        home = resolve_home(home)
        with (
            closing(connect_readonly_database(database_path(home))) as connection,
            sqlite_read_snapshot(connection),
        ):
            facts = profile_model_round_facts(
                connection,
                preset_id=preset_id,
                authority_scope=f"app_home:{home}",
                move_id=move_id,
                selection_event_type=SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
            )
            if facts is None:
                return None
            run = _run(connection, home, preset_id, facts)
        return next(
            (
                {**{key: value for key, value in run.items() if key != "rounds"}, "round": item}
                for item in run["rounds"]
                if item["move_id"] == move_id
            ),
            None,
        )
    except Exception:
        raise AgentDebugHistoryUnavailable("agent_debug_history_unavailable") from None


class _TransactionReader:
    def __init__(self, connection, home):
        self._connection = connection
        self._reader = SQLiteSequentialInspectionReader(
            database_path(home),
            vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
        )

    def read_sequential_inspection_snapshot(self, **values):
        rows = self._reader.read_in_transaction(
            self._connection,
            **values,
            move_chunk_validator=validate_sequential_inspection_move_chunk,
        )
        return None if rows is None else sequential_inspection_snapshot_from_sqlite_rows(rows)


def _run(connection, home, preset_id, facts):
    turn, job, run = facts.turn, facts.job, facts.run
    metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    require_profile_lineage(turn, facts.accepted, job, preset_id, metadata)
    function_tools = turn.execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    if function_tools:
        result = inspect_function_tool_run_in_transaction(
            connection, home=home, job_id=job.id, page_limit=MAX_DEBUG_MOVES
        )
        record = None if result is None else result["record"]
        if record is None or (record["turn_id"], record["session_id"]) != (
            turn.turn_id,
            turn.conversation_id,
        ):
            raise ValueError
        page = record["moves"]
    else:
        result = SequentialAgentRunInspector(_TransactionReader(connection, home)).inspect(
            job_id=job.id,
            page_limit=MAX_DEBUG_MOVES,
        )
        record = result.record
        if record is None:
            raise ValueError
        page = record["move_page"]
        if not facts.early_link:
            terminal_types = {
                "completed": AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
                "failed": AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
                "outcome_unknown": AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
                "cancelled": AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
            }
            if (
                facts.latest.event_type != terminal_types.get(turn.state.value)
                or facts.latest.source != AGENT_SESSION_TURN_EVENT_SOURCE
                or (facts.latest.id, facts.latest.sequence)
                != (turn.latest_event_id, turn.latest_event_sequence)
                or any(
                    facts.latest.payload.get(key) != value
                    for key, value in {
                        "turn_id": turn.turn_id,
                        "job_id": job.id,
                        "run_id": run.id,
                    }.items()
                )
            ):
                raise ValueError
    if (
        (record["job_id"], record["run_id"], record["execution_profile"])
        != (job.id, run.id, turn.execution_profile)
        or (record["job_state"], record["run_state"], record["move_count"])
        != (job.state.value, run.state.value, facts.move_count)
        or len(page["items"]) != len(facts.moves)
    ):
        raise ValueError
    rounds = []
    for move, selections, item in zip(facts.moves, facts.selections, page["items"], strict=True):
        if (item["move_id"], item["sequence"], item["move_type"]) != (
            move.id,
            move.sequence,
            move.move_type,
        ):
            raise ValueError
        if item["state"] != move.state.value or function_tools and item["metadata"] != move.payload:
            raise ValueError
        if move.move_type != "agent.run.model_inference.v1":
            continue
        payload = validate_agent_run_sequential_move_metadata_payload(move.payload)
        if len(selections) != 1:
            raise ValueError
        selection_event = selections[0]
        selection = validate_agent_run_sequential_model_input_selection_payload(
            selection_event.payload
        )
        if (
            selection_event.source != AGENT_RUN_EVENT_SOURCE
            or selection_event.actor_id != metadata["agent_provider_plugin_id"]
            or not function_tools
            and item["selection_event_id"] != selection_event.id
            or any(
                selection[key] != value
                for key, value in {
                    "job_id": job.id,
                    "run_id": run.id,
                    "move_id": move.id,
                    "invocation_id": metadata["invocation_id"],
                    "binding_digest": metadata["binding_digest"],
                    "execution_profile": turn.execution_profile,
                }.items()
            )
        ):
            raise ValueError
        rounds.append(
            {
                "move_id": move.id,
                "sequence": move.sequence,
                "ordinal": len(rounds) + 1,
                "created_at": move.created_at,
                "selection": to_json_compatible(selection),
                "metadata": to_json_compatible(payload),
                "memory": _memory(facts.moves, move, selection["memory_recall_move_id"]),
                "state": item["state"],
            }
        )
    return {
        "run_id": run.id,
        "job_id": job.id,
        "session_id": turn.conversation_id,
        "turn_id": turn.turn_id,
        "profile_revision": turn.selection.preset_revision,
        "created_at": run.created_at,
        "rounds_limited": facts.move_count > MAX_DEBUG_MOVES,
        "rounds": rounds,
    }


def _memory(moves, model_move, memory_id):
    if memory_id is None:
        return None
    matches = tuple(move for move in moves if move.id == memory_id)
    if len(matches) != 1:
        raise ValueError
    memory = matches[0]
    if (
        memory.move_type != "agent.run.memory_recall.v1"
        or memory.sequence >= model_move.sequence
        or memory.state.value != "completed"
    ):
        raise ValueError
    return {
        "move_id": memory.id,
        "sequence": memory.sequence,
        "state": memory.state.value,
        "created_at": memory.created_at,
        "metadata": to_json_compatible(
            validate_agent_run_sequential_move_metadata_payload(memory.payload)
        ),
    }
