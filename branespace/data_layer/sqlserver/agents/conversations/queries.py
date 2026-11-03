"""Native conversation metadata queries, including activity and private candidates."""

_SESSION_COLUMNS = """
SELECT b.id AS conversation_id, b.source_event_id, b.created_at,
    GREATEST(s.updated_at, COALESCE(
        (SELECT t.updated_at FROM conversation_agent_turns t
         WHERE t.conversation_id=b.id ORDER BY t.accepted_event_sequence DESC
         OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY), b.created_at)) AS updated_at,
    (SELECT COUNT(*) FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id) AS turn_count,
    (SELECT t.submitted_content_object_id FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id ORDER BY t.accepted_event_sequence
        OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY) AS first_submitted_content_object_id,
    (SELECT t.turn_id FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id ORDER BY t.accepted_event_sequence DESC
        OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY) AS latest_turn_id,
    (SELECT t.state FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id ORDER BY t.accepted_event_sequence DESC
        OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY) AS latest_turn_state,
    (SELECT t.turn_id FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id AND t.state IN ('queued','running','cancellation_requested')
        ORDER BY t.accepted_event_sequence OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY) AS active_turn_id,
    (SELECT t.state FROM conversation_agent_turns t
        WHERE t.conversation_id=b.id AND t.state IN ('queued','running','cancellation_requested')
        ORDER BY t.accepted_event_sequence OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY) AS active_turn_state,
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
 AND b.id NOT IN (SELECT id FROM (SELECT j.[value] AS id FROM OPENJSON(%(excluded)s) j) AS derived_0)
"""

CANONICAL_UNARCHIVED = (
    "\n AND COALESCE((SELECT CASE WHEN e.event_type='kernel.conversation.session.archived'\n    "
    "AND e.source='kernel.conversation.runtime'\n    AND ((CASE "
    "[__core__].core_json_type(e.payload_json,N'$',N'archived') WHEN 0 THEN 'null' WHEN 1 THEN "
    "'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN 'array' WHEN 5 THEN "
    "'object' END)='boolean' AND ([__core__].core_json_scalar(e.payload_json,N'$',N'archived',N"
    "'3') COLLATE Latin1_General_100_BIN2_UTF8)=N'true' AND (CASE "
    "[__core__].core_json_type(e.payload_json,N'$',N'schema_version') WHEN 0 THEN 'null' WHEN "
    "1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN 'array' WHEN 5 "
    "THEN 'object' END)='number' AND TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(e."
    "payload_json,N'$',N'schema_version',N'2') COLLATE Latin1_General_100_BIN2_UTF8))=1)\n    "
    "THEN 1 ELSE 0 END FROM events e\n    WHERE e.event_type IN "
    "('kernel.conversation.session.archived','kernel.conversation.session.restored')\n    AND "
    "((CASE [__core__].core_json_type(e.payload_json,N'$',N'session_id') WHEN 0 THEN 'null' "
    "WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN 'array' WHEN "
    "5 THEN 'object' END)='string' AND CONVERT(varbinary(max),([__core__].core_json_scalar(e.pa"
    "yload_json,N'$',N'session_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbina"
    "ry(max),b.id))\n    ORDER BY e.sequence DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY), 0)=0\n"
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
    "AND parent.target_id NOT IN (SELECT id FROM (SELECT j.[value] AS id FROM "
    "OPENJSON(%(excluded)s) j) AS derived_0))\nORDER BY r.created_at COLLATE "
    "Latin1_General_100_BIN2_UTF8, r.id COLLATE Latin1_General_100_BIN2_UTF8 OFFSET 0 ROWS "
    "FETCH NEXT %(limit)s ROWS ONLY\n"
)
