-- Exact graph publication evidence and bounded connection-creation lookup.
ALTER TABLE agent_tool_remote_sources ADD COLUMN relation_event_id TEXT COLLATE "C" REFERENCES events(id);

UPDATE agent_tool_remote_sources SET relation_event_id=(SELECT changed.id FROM (SELECT source_id,id,sequence,ROW_NUMBER() OVER (PARTITION BY source_id ORDER BY sequence DESC) AS latest_change
    FROM (
        SELECT remote_source_id AS source_id,id,sequence,(payload_json::jsonb #>> '{connection_id}') COLLATE "C" AS connection_id,
            (payload_json::jsonb #>> '{connection_created_event_id}') COLLATE "C" AS creation_id,
            LAG((payload_json::jsonb #>> '{connection_id}') COLLATE "C") OVER (PARTITION BY remote_source_id ORDER BY sequence) AS previous_connection,
            LAG((payload_json::jsonb #>> '{connection_created_event_id}') COLLATE "C") OVER (PARTITION BY remote_source_id ORDER BY sequence) AS previous_creation,
            ROW_NUMBER() OVER (PARTITION BY remote_source_id ORDER BY sequence) AS source_position
        FROM events WHERE event_type IN ('kernel.agent_tool.remote_source.created','kernel.agent_tool.remote_source.updated')
            AND remote_source_id IS NOT NULL
    ) history WHERE source_position=1 OR connection_id<>previous_connection OR creation_id<>previous_creation) changed WHERE changed.source_id=agent_tool_remote_sources.source_brane_id AND changed.latest_change=1);

CREATE INDEX remote_source_connection_creation_idx ON events (oauth_connection_id,event_type,sequence);

