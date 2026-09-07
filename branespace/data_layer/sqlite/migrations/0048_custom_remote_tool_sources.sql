-- Canonical source events contain complete source metadata. This table and
-- the source/connection relation are replaceable projections of that history.
CREATE TABLE agent_tool_remote_sources (
    source_brane_id TEXT PRIMARY KEY NOT NULL REFERENCES branes(id),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision > 0),
    state TEXT NOT NULL CHECK (state IN ('active', 'disabled', 'deleted')),
    content_json TEXT NOT NULL CHECK (
        length(CAST(content_json AS BLOB)) <= 8192 AND json_valid(content_json)
        AND json_type(content_json) = 'object'
        AND json_extract(content_json, '$.schema_id') IS 'agent.tool.remote_source.custom.v1'
        AND json_type(content_json, '$.schema_version') IS 'integer'
        AND json_extract(content_json, '$.schema_version') IS 1
    ),
    content_digest TEXT NOT NULL,
    connection_id TEXT NOT NULL REFERENCES connections(connection_id),
    connection_created_event_id TEXT NOT NULL REFERENCES events(id),
    source_binding_digest TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id)
);

CREATE INDEX agent_tool_remote_source_event_lineage
    ON events(json_extract(payload_json, '$.source_brane_id'), sequence)
    WHERE source = 'kernel.agent_tools' AND event_type IN (
        'kernel.agent_tool.remote_source.created', 'kernel.agent_tool.remote_source.updated',
        'kernel.agent_tool.remote_source.disabled', 'kernel.agent_tool.remote_source.deleted'
    );
