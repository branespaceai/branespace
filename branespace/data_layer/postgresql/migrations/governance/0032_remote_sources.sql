-- Closed source facts are canonical; this normalized table is only their projection.
CREATE TABLE agent_tool_remote_sources (
    source_brane_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    revision BIGINT NOT NULL CHECK (revision > 0),
    state TEXT COLLATE "C" NOT NULL CHECK (state IN ('active', 'disabled', 'deleted')),
    content_json TEXT NOT NULL CHECK (
        octet_length(content_json) <= 8192
        AND jsonb_typeof(content_json::jsonb) = 'object'
        AND (content_json::jsonb ->> 'schema_id') IS NOT DISTINCT FROM 'agent.tool.remote_source.custom.v1'
        AND (content_json::jsonb -> 'schema_version') IS NOT DISTINCT FROM '1'::jsonb
    ),
    content_digest TEXT COLLATE "C" NOT NULL,
    connection_id TEXT COLLATE "C" NOT NULL REFERENCES connections(connection_id),
    connection_created_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    source_binding_digest TEXT COLLATE "C" NOT NULL,
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id)
);

CREATE INDEX agent_tool_remote_source_event_lineage
    ON events(((payload_json::jsonb ->> 'source_brane_id') COLLATE "C"), sequence)
    WHERE source = 'kernel.agent_tools' AND event_type IN (
        'kernel.agent_tool.remote_source.created', 'kernel.agent_tool.remote_source.updated',
        'kernel.agent_tool.remote_source.disabled', 'kernel.agent_tool.remote_source.deleted'
    );
