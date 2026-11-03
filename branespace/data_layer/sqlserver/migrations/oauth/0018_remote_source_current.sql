-- Exact graph publication evidence and bounded connection-creation lookup.
ALTER TABLE agent_tool_remote_sources ADD relation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NULL REFERENCES events(id) CHECK (DATALENGTH(relation_event_id)<=72)
/
UPDATE target SET relation_event_id=changed.id FROM agent_tool_remote_sources target JOIN (SELECT source_id,id,sequence,ROW_NUMBER() OVER (PARTITION BY source_id ORDER BY sequence DESC) AS latest_change
    FROM (
        SELECT remote_source_id AS source_id,id,sequence,JSON_VALUE(payload_json, '$.connection_id') AS connection_id,
            JSON_VALUE(payload_json, '$.connection_created_event_id') AS creation_id,
            LAG(JSON_VALUE(payload_json, '$.connection_id')) OVER (PARTITION BY remote_source_id ORDER BY sequence) AS previous_connection,
            LAG(JSON_VALUE(payload_json, '$.connection_created_event_id')) OVER (PARTITION BY remote_source_id ORDER BY sequence) AS previous_creation,
            ROW_NUMBER() OVER (PARTITION BY remote_source_id ORDER BY sequence) AS source_position
        FROM events WHERE event_type IN ('kernel.agent_tool.remote_source.created','kernel.agent_tool.remote_source.updated')
            AND remote_source_id IS NOT NULL
    ) history WHERE source_position=1 OR connection_id<>previous_connection OR creation_id<>previous_creation) changed ON changed.source_id=target.source_brane_id AND changed.latest_change=1
/
CREATE INDEX remote_source_connection_creation_idx ON events (oauth_connection_id,sequence) WHERE event_type='kernel.connection.created'
/
