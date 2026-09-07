"""Bind the approved conversation turn within initial lifecycle consumption.

This is private application composition, not a separate binding command. The
canonical turn state, exact saved selection and approved request must agree.
"""

from __future__ import annotations

from contextlib import closing

from branespace.app.services.agent_runs.function_tools.turn_facts import require_function_tool_turn
from branespace.data_layer.sqlite.agent_run_delegations.function_tool_turns import (
    function_tool_turn_by_id,
)
from branespace.data_layer.sqlite.conversation_agent_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agent_tools.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
    validate_function_tool_turn_run_bound,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnState,
)


class FunctionToolTurnBindingUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("function_tool_turn_binding_unavailable")


def require_unbound_function_tool_turn(connection, *, consent):
    try:
        rows = _turn_for_consent(connection, consent)
        turn = rows.turn
        if any(
            getattr(turn, key) is not None
            for key in ("agent_run_invocation_id", "job_id", "run_id", "move_id")
        ) or any(
            event.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE for event in rows.lifecycle
        ):
            raise ValueError
        return turn
    except Exception:
        raise FunctionToolTurnBindingUnavailable() from None


def bind_consumed_function_tool_turn(*, connection, transactions, scope, consent, challenge):
    transactions.require_active_for_connection(scope, connection=connection)
    turn = require_unbound_function_tool_turn(connection, consent=consent)
    payload = _payload(turn, consent, challenge, previous_revision=turn.revision)
    event = SQLiteEventStore(connection).append(
        event_type=FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload=payload,
    )
    return SQLiteAgentSessionTurnStore(connection).mark_function_tool_run_bound(
        expected=turn,
        payload=payload,
        event_id=event.id,
        event_sequence=event.sequence,
        timestamp=event.created_at,
    )


def read_bound_function_tool_turn(*, consent, challenge):
    """Strict live-launch readback; cancellation or projection drift never launches."""
    try:
        with (
            closing(connect_readonly_database(database_path(consent.profile.home))) as connection,
            sqlite_read_snapshot(connection),
        ):
            rows = _turn_for_consent(connection, consent)
            turn, event = rows.turn, rows.lifecycle[-1]
            if (
                event.event_type != FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
                or event.payload
                != _payload(turn, consent, challenge, previous_revision=turn.revision - 1)
                or turn.move_id is not None
            ):
                raise ValueError
            return turn
    except Exception:
        raise FunctionToolTurnBindingUnavailable() from None


def _turn_for_consent(connection, consent):
    metadata = consent.prepare_result.plan.payload["request"]["metadata"][
        "branespace.conversation_turn.v1"
    ]
    rows = function_tool_turn_by_id(connection, turn_id=metadata["turn_id"])
    if rows is None:
        raise ValueError
    turn = require_function_tool_turn(rows)
    profile, binding = consent.profile.record, consent.binding.payload
    if (
        turn.state is not AgentSessionTurnState.RUNNING
        or turn.execution_profile != binding["execution_profile"]
        or turn.command_origin != "local.cli"
        or turn.selection.preset_id != profile.preset_id
        or turn.selection.preset_revision != profile.revision
        or any(
            getattr(turn.selection, key) != binding[key]
            for key in (
                "agent_provider_id",
                "agent_provider_plugin_id",
                "model_provider_id",
                "model_provider_plugin_id",
                "model_id",
            )
        )
        or metadata
        != {
            "schema_version": 1,
            "turn_id": turn.turn_id,
            "conversation_id": turn.conversation_id,
            "accepted_event_id": turn.accepted_event_id,
            "claimed_generation_id": turn.claimed_generation_id,
            "preset_id": turn.selection.preset_id,
            "preset_revision": turn.selection.preset_revision,
            "conversation_authority_agent_provider_id": turn.conversation_authority_agent_provider_id,
            "conversation_authority_agent_provider_plugin_id": turn.conversation_authority_agent_provider_plugin_id,
        }
    ):
        raise ValueError
    return rows


def _payload(turn, consent, challenge, *, previous_revision):
    if challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED:
        raise ValueError
    plan = consent.prepare_result.plan.payload
    return validate_function_tool_turn_run_bound(
        {
            "schema_version": 1,
            "turn_id": turn.turn_id,
            "conversation_id": turn.conversation_id,
            "accepted_event_id": turn.accepted_event_id,
            "previous_revision": previous_revision,
            "generation_id": turn.claimed_generation_id,
            "host_generation_id": consent.binding.payload["host_generation_id"],
            "execution_profile": consent.binding.payload["execution_profile"],
            "preset_id": plan["saved_profile_id"],
            "preset_revision": plan["saved_profile_revision"],
            "agent_run_invocation_id": plan["invocation_id"],
            "job_id": challenge.payload["job_id"],
            "run_id": challenge.payload["run_id"],
            "agent_binding_digest": consent.binding.digest,
            "initial_challenge_id": challenge.challenge_id,
            "plan_commitment": consent.prepare_result.plan_commitment,
        }
    )
