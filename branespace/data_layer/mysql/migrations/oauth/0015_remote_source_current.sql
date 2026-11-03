-- Exact graph publication evidence and bounded connection-creation lookup.
ALTER TABLE agent_tool_remote_sources ADD relation_event_id VARCHAR(36), ADD FOREIGN KEY (relation_event_id) REFERENCES events(id)
/
UPDATE agent_tool_remote_sources target JOIN (SELECT source_id,id,sequence,ROW_NUMBER() OVER (PARTITION BY source_id ORDER BY sequence DESC) AS latest_change
    FROM (
        SELECT remote_source_id AS source_id,id,sequence,(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.connection_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.connection_id')) COLLATE utf8mb4_0900_bin) END) AS connection_id,
            (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.connection_created_event_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.connection_created_event_id')) COLLATE utf8mb4_0900_bin) END) AS creation_id,
            LAG((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.connection_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.connection_id')) COLLATE utf8mb4_0900_bin) END)) OVER (PARTITION BY remote_source_id ORDER BY sequence) AS previous_connection,
            LAG((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.connection_created_event_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.connection_created_event_id')) COLLATE utf8mb4_0900_bin) END)) OVER (PARTITION BY remote_source_id ORDER BY sequence) AS previous_creation,
            ROW_NUMBER() OVER (PARTITION BY remote_source_id ORDER BY sequence) AS source_position
        FROM events WHERE event_type IN ('kernel.agent_tool.remote_source.created','kernel.agent_tool.remote_source.updated')
            AND remote_source_id IS NOT NULL
    ) history WHERE source_position=1 OR connection_id<>previous_connection OR creation_id<>previous_creation) changed ON changed.source_id=target.source_brane_id AND changed.latest_change=1 SET target.relation_event_id=changed.id
/
CREATE INDEX remote_source_connection_creation_idx ON events (oauth_connection_id(37),event_type(64),sequence)
/
