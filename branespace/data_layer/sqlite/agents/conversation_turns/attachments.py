"""Read-only attachment origin facts; no transcript or artifact bytes are read."""

from __future__ import annotations

import sqlite3

from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    AgentSessionTurnRecord,
)


def first_appearance_attachment_versions(
    connection: sqlite3.Connection, record: AgentSessionTurnRecord
) -> frozenset[str]:
    """Bound the result to this turn's sealed inputs, excluding any earlier origin."""
    rows = connection.execute(
        """
        SELECT attachment.artifact_version_id
        FROM conversation_agent_turn_attachments AS attachment
        JOIN conversation_agent_turns AS current ON current.turn_id = attachment.turn_id
        WHERE current.turn_id = ? AND current.conversation_id = ?
          AND current.accepted_event_sequence = ?
          AND NOT EXISTS (
            SELECT 1
            FROM relation_participants AS version
            JOIN relations AS relation ON relation.id = version.relation_id
            JOIN relation_participants AS origin ON origin.relation_id = relation.id
              AND origin.role = 'turn' AND origin.target_type = 'brane'
            JOIN conversation_agent_turns AS earlier ON earlier.turn_id = origin.target_id
            WHERE version.target_type = 'brane'
              AND version.target_id = attachment.artifact_version_id
              AND ((relation.relation_type = ? AND version.role = 'artifact_version')
                OR (relation.relation_type = ? AND version.role = 'version'))
              AND earlier.conversation_id = current.conversation_id
              AND earlier.accepted_event_sequence < current.accepted_event_sequence
          )
        ORDER BY attachment.position
        LIMIT 8
        """,
        (
            record.turn_id,
            record.conversation_id,
            record.accepted_event_sequence,
            CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
            CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
        ),
    ).fetchall()
    return frozenset(row["artifact_version_id"] for row in rows)
