-- Exact graph publication evidence and bounded connection-creation lookup.
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE agent_tool_remote_sources ADD (relation_event_id VARCHAR2(36 BYTE) REFERENCES events(id))';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_E4467A36AF25 COMPILE';
END;
/
UPDATE agent_tool_remote_sources SET relation_event_id=(SELECT changed.id FROM (SELECT source_id,id,sequence,ROW_NUMBER() OVER (PARTITION BY source_id ORDER BY sequence DESC) AS latest_change
    FROM (
        SELECT remote_source_id AS source_id,id,sequence,JSON_VALUE(payload_json, '$.connection_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR) AS connection_id,
            JSON_VALUE(payload_json, '$.connection_created_event_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR) AS creation_id,
            LAG(JSON_VALUE(payload_json, '$.connection_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR)) OVER (PARTITION BY remote_source_id ORDER BY sequence) AS previous_connection,
            LAG(JSON_VALUE(payload_json, '$.connection_created_event_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR)) OVER (PARTITION BY remote_source_id ORDER BY sequence) AS previous_creation,
            ROW_NUMBER() OVER (PARTITION BY remote_source_id ORDER BY sequence) AS source_position
        FROM events WHERE event_type IN ('kernel.agent_tool.remote_source.created','kernel.agent_tool.remote_source.updated')
            AND remote_source_id IS NOT NULL
    ) history WHERE source_position=1 OR connection_id<>previous_connection OR creation_id<>previous_creation) changed WHERE changed.source_id=agent_tool_remote_sources.source_brane_id AND changed.latest_change=1)
/
CREATE INDEX remote_source_connection_creation_idx ON events (oauth_connection_id,event_type,sequence)
/
