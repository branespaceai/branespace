"""Shared bounded projection and canonical challenge query parts for turns."""

from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
)
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)

TURN_FIELDS = tuple(
    name
    for name in AgentSessionTurnRecord.__dataclass_fields__
    if name not in {"selection", "attachments", "attachment_egress_confirmed"}
)
SELECTION_FIELDS = tuple(AgentSessionTurnSelection.__dataclass_fields__)


def turn_projection_parts(turn_id, *, dialect):
    native = _Native(dialect)
    bind, table = native.bind, native.table
    history_field = "history_transition_id" if dialect == "sqlite" else "history_id"
    return (
        [
            f"iv_projection AS (SELECT * FROM {table('conversation_agent_turns')} "
            f"WHERE turn_id={bind('iv_turn_id')})"
        ],
        [
            "SELECT 'iv_projection' AS record_role,turn_id AS record_key,0 AS record_position "
            "FROM iv_projection"
        ],
        [
            f"iv_turn.{name} AS iv_turn_{name}"
            for name in (*TURN_FIELDS, *SELECTION_FIELDS, history_field)
        ],
        [
            "LEFT JOIN iv_projection iv_turn ON k.record_role='iv_projection' "
            "AND iv_turn.turn_id=k.record_key"
        ],
        {"iv_turn_id": turn_id},
    )


def turn_challenge_parts(*, dialect, challenge_fields):
    native = _Native(dialect)
    bind, table = native.bind, native.table
    # The challenge selector comes from the bounded canonical lifecycle, never
    # from a caller or the mutable turn projection.
    return (
        [
            f"iv_challenge_ids AS (SELECT {native.identity('initial_challenge_id')} AS challenge_id "
            "FROM ft_turn_lifecycle l " + ("CROSS JOIN " if dialect == "sqlite" else "JOIN ")
            + f"{table('events')} e ON e.id=l.id "
            f"WHERE l.ordinal<=6 AND e.event_type={bind('iv_bound_kind')})",
            f"iv_challenges AS (SELECT c.* FROM {table('agent_run_sequential_supervised_challenges')} c "
            "WHERE c.challenge_id IN (SELECT challenge_id FROM iv_challenge_ids))",
        ],
        [
            "SELECT 'iv_challenge' AS record_role,challenge_id AS record_key,0 AS record_position "
            "FROM iv_challenges"
        ],
        [f"iv_challenge.{name} AS iv_challenge_{name}" for name in challenge_fields],
        [
            "LEFT JOIN iv_challenges iv_challenge ON k.record_role='iv_challenge' "
            "AND iv_challenge.challenge_id=k.record_key"
        ],
        {"iv_bound_kind": FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE},
    )
