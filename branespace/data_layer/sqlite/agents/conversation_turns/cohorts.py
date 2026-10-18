"""Native turn-history projection; canonical acceptance supplies the cohort."""

from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError

CURRENT_TRANSITION = """(SELECT id FROM events
WHERE event_type = 'kernel.storage.history_transitioned.v1' ORDER BY sequence DESC LIMIT 1)"""
TRANSITION_BEFORE = """(SELECT id FROM events
WHERE event_type = 'kernel.storage.history_transitioned.v1' AND sequence < ?
ORDER BY sequence DESC LIMIT 1)"""


def require_projection(connection, turn_id, history):
    row = connection.execute(
        "SELECT history_transition_id FROM conversation_agent_turns WHERE turn_id = ?", (turn_id,)
    ).fetchone()
    if row is None or row["history_transition_id"] != history.transition_event_id:
        raise AgentSessionTurnValidationError(
            "Turn history projection contradicts canonical acceptance."
        )


def require_current(record, current):
    if record.accepted_event_sequence <= (current.transition_sequence or 0):
        raise AgentSessionTurnValidationError("Historical turn grants no current worker authority.")
