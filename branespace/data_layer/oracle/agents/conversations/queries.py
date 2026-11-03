"""Native conversation metadata queries, including activity and private candidates."""

_SESSION_COLUMNS = """
SELECT b.id AS conversation_id, b.source_event_id, b.created_at,
    GREATEST(s.updated_at, COALESCE(
        (SELECT t.updated_at FROM conversation_agent_turns t
         WHERE t.conversation_id=b.id ORDER BY t.accepted_event_sequence DESC
         FETCH FIRST 1 ROW ONLY), b.created_at)) AS updated_at,
    (SELECT COUNT(*) FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id) AS turn_count,
    (SELECT t.submitted_content_object_id FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id ORDER BY t.accepted_event_sequence
        FETCH FIRST 1 ROW ONLY) AS first_submitted_content_object_id,
    (SELECT t.turn_id FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id ORDER BY t.accepted_event_sequence DESC
        FETCH FIRST 1 ROW ONLY) AS latest_turn_id,
    (SELECT t.state FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id ORDER BY t.accepted_event_sequence DESC
        FETCH FIRST 1 ROW ONLY) AS latest_turn_state,
    (SELECT t.turn_id FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id AND t.state IN ('queued','running','cancellation_requested')
        ORDER BY t.accepted_event_sequence FETCH FIRST 1 ROW ONLY) AS active_turn_id,
    (SELECT t.state FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id AND t.state IN ('queued','running','cancellation_requested')
        ORDER BY t.accepted_event_sequence FETCH FIRST 1 ROW ONLY) AS active_turn_state,
    s.title_override, s.archived, s.revision AS session_revision,
    s.latest_event_id AS metadata_event_id, s.latest_event_sequence AS metadata_event_sequence"""
_SESSION_FROM = """
FROM branes b JOIN conversation_agent_sessions s ON s.conversation_id=b.id"""
_SESSION_WHERE = """
WHERE b.brane_type='core.conversation'
"""

SELECT_SESSION = _SESSION_COLUMNS + _SESSION_FROM + _SESSION_WHERE
SELECT_PRIVATE_SESSION = (
    _SESSION_COLUMNS
    + ", own.ownership_relation_id AS owner_relation_id, own.source_event_id AS owner_event_id"
    + _SESSION_FROM
    + "\nJOIN resource_ownerships own ON own.resource_id = b.id"
    + _SESSION_WHERE
)

OWNERSHIP = """
 AND own.principal_id=:principal_id AND own.private_space_id=:space_id
 AND b.id NOT IN (SELECT id FROM JSON_TABLE(:excluded, '$[*]'
    COLUMNS (id VARCHAR2(36 CHAR) PATH '$')))
"""

CANONICAL_UNARCHIVED = """
 AND COALESCE((SELECT CASE WHEN e.event_type='kernel.conversation.session.archived'
    AND e.source='kernel.conversation.runtime'
    AND JSON_EXISTS(e.payload_json, '$?(@.archived.type() == "boolean" && @.archived == true
        && @.schema_version.type() == "number" && @.schema_version == 1)')
    THEN 1 ELSE 0 END FROM events e
    WHERE e.event_type IN ('kernel.conversation.session.archived','kernel.conversation.session.restored')
    AND JSON_EXISTS(e.payload_json, '$?(@.session_id.type() == "string" && @.session_id == $identity)'
        PASSING b.id AS "identity")
    ORDER BY e.sequence DESC FETCH FIRST 1 ROW ONLY), 0)=0
"""

MESSAGE_RELATIONS = """
SELECT r.id FROM relations r WHERE r.relation_type=:relation_type
    AND EXISTS (SELECT 1 FROM relation_participants e WHERE e.relation_id=r.id
        AND e.target_type='event' AND e.target_id=:event_id)
    AND EXISTS (
        SELECT 1 FROM relation_participants m
        JOIN relation_participants member ON member.target_id=m.target_id
            AND member.target_type='brane' AND member.role='message'
        JOIN relations membership ON membership.id=member.relation_id
            AND membership.relation_type='core.conversation.has_message'
        JOIN relation_participants parent ON parent.relation_id=membership.id
            AND parent.target_type='brane' AND parent.role='conversation'
        JOIN resource_ownerships own ON own.resource_id=parent.target_id
        WHERE m.relation_id=r.id AND m.role='message' AND m.target_type='brane'
            AND own.principal_id=:principal_id AND own.private_space_id=:space_id
            AND parent.target_id NOT IN (SELECT id FROM JSON_TABLE(:excluded, '$[*]'
                COLUMNS (id VARCHAR2(36 CHAR) PATH '$'))))
ORDER BY r.created_at COLLATE BINARY, r.id COLLATE BINARY FETCH FIRST :limit ROWS ONLY
"""
