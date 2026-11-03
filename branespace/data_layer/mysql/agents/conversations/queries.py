"""Native conversation metadata queries, including activity and private candidates."""

_SESSION_COLUMNS = """
SELECT b.id AS conversation_id, b.source_event_id, b.created_at,
    GREATEST(s.updated_at, COALESCE(
        (SELECT t.updated_at FROM conversation_agent_turns t
         WHERE t.conversation_id=b.id ORDER BY t.accepted_event_sequence DESC
         LIMIT 1), b.created_at)) AS updated_at,
    (SELECT COUNT(*) FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id) AS turn_count,
    (SELECT t.submitted_content_object_id FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id ORDER BY t.accepted_event_sequence
        LIMIT 1) AS first_submitted_content_object_id,
    (SELECT t.turn_id FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id ORDER BY t.accepted_event_sequence DESC
        LIMIT 1) AS latest_turn_id,
    (SELECT t.state FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id ORDER BY t.accepted_event_sequence DESC
        LIMIT 1) AS latest_turn_state,
    (SELECT t.turn_id FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id AND t.state IN ('queued','running','cancellation_requested')
        ORDER BY t.accepted_event_sequence LIMIT 1) AS active_turn_id,
    (SELECT t.state FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id AND t.state IN ('queued','running','cancellation_requested')
        ORDER BY t.accepted_event_sequence LIMIT 1) AS active_turn_state,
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
 AND own.principal_id=%(principal_id)s AND own.private_space_id=%(space_id)s
 AND b.id NOT IN (SELECT id FROM JSON_TABLE(%(excluded)s, '$[*]'
    COLUMNS (id VARCHAR(36) PATH '$')) AS json_input_0)
"""

CANONICAL_UNARCHIVED = (
    "\n AND COALESCE((SELECT CASE WHEN e.event_type='kernel.conversation.session.archived'\n "
    "   AND e.source='kernel.conversation.runtime'\n    AND ((CASE "
    "(JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.archived')) COLLATE utf8mb4_0900_bin) WHEN "
    "'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE "
    "LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.archived')) COLLATE "
    "utf8mb4_0900_bin)) END)='boolean' AND (JSON_TYPE(JSON_EXTRACT(e.payload_json, "
    "'$.archived')) COLLATE utf8mb4_0900_bin)='BOOLEAN' AND "
    "(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.archived')) COLLATE "
    "utf8mb4_0900_bin)='true' AND (CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, "
    "'$.schema_version')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN "
    "'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE "
    "LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.schema_version')) COLLATE "
    "utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(e.payload_json, "
    "'$.schema_version')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND "
    "JSON_EXTRACT(e.payload_json, '$.schema_version')=1)\n    THEN 1 ELSE 0 END FROM events "
    "e\n    WHERE e.event_type IN ('kernel.conversation.session.archived','kernel.conversati"
    "on.session.restored')\n    AND ((CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, "
    "'$.session_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' "
    "THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE "
    "LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE "
    "utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, "
    "'$.session_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = b.id)\n    ORDER "
    "BY e.sequence DESC LIMIT 1), 0)=0\n"
)

MESSAGE_RELATIONS = (
    "\nSELECT r.id FROM relations r WHERE r.relation_type=%(relation_type)s\n    AND EXISTS "
    "(SELECT 1 FROM relation_participants e WHERE e.relation_id=r.id\n        AND "
    "e.target_type='event' AND e.target_id=%(event_id)s)\n    AND EXISTS (\n        SELECT 1 "
    "FROM relation_participants m\n        JOIN relation_participants member ON "
    "member.target_id=m.target_id\n            AND member.target_type='brane' AND "
    "member.role='message'\n        JOIN relations membership ON "
    "membership.id=member.relation_id\n            AND "
    "membership.relation_type='core.conversation.has_message'\n        JOIN "
    "relation_participants parent ON parent.relation_id=membership.id\n            AND "
    "parent.target_type='brane' AND parent.role='conversation'\n        JOIN "
    "resource_ownerships own ON own.resource_id=parent.target_id\n        WHERE "
    "m.relation_id=r.id AND m.role='message' AND m.target_type='brane'\n            AND "
    "own.principal_id=%(principal_id)s AND own.private_space_id=%(space_id)s\n            "
    "AND parent.target_id NOT IN (SELECT id FROM JSON_TABLE(%(excluded)s, '$[*]'\n          "
    "      COLUMNS (id VARCHAR(36) PATH '$')) AS json_input_0))\nORDER BY r.created_at "
    "COLLATE utf8mb4_0900_bin, r.id COLLATE utf8mb4_0900_bin LIMIT %(limit)s\n"
)
