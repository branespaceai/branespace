CREATE TABLE conversation_agent_turn_attachments (
    turn_id TEXT NOT NULL REFERENCES conversation_agent_turns(turn_id) ON DELETE CASCADE CHECK (
        typeof(turn_id) = 'text' AND length(turn_id) = 36
    ),
    position INTEGER NOT NULL CHECK (
        typeof(position) = 'integer' AND position BETWEEN 1 AND 8
    ),
    relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id) CHECK (
        typeof(relation_id) = 'text' AND length(relation_id) = 36
    ),
    artifact_id TEXT NOT NULL REFERENCES branes(id) CHECK (
        typeof(artifact_id) = 'text' AND length(artifact_id) = 36
    ),
    artifact_version_id TEXT NOT NULL REFERENCES branes(id) CHECK (
        typeof(artifact_version_id) = 'text' AND length(artifact_version_id) = 36
    ),
    content_object_id TEXT NOT NULL CHECK (
        typeof(content_object_id) = 'text'
        AND length(content_object_id) = 64
        AND content_object_id NOT GLOB '*[^0123456789abcdef]*'
    ),
    display_name TEXT NOT NULL CHECK (
        typeof(display_name) = 'text'
        AND length(CAST(display_name AS BLOB)) BETWEEN 1 AND 255
        AND display_name = trim(display_name)
        AND instr(display_name, char(0)) = 0
    ),
    media_type TEXT NOT NULL CHECK (
        typeof(media_type) = 'text'
        AND length(CAST(media_type AS BLOB)) BETWEEN 1 AND 127
        AND media_type = trim(media_type)
        AND instr(media_type, char(0)) = 0
    ),
    size_bytes INTEGER NOT NULL CHECK (
        typeof(size_bytes) = 'integer' AND size_bytes BETWEEN 0 AND 16777216
    ),
    egress_confirmed INTEGER NOT NULL CHECK (
        typeof(egress_confirmed) = 'integer' AND egress_confirmed = 1
    ),
    PRIMARY KEY (turn_id, position),
    UNIQUE (turn_id, artifact_version_id)
);

CREATE INDEX conversation_agent_turn_attachments_version_idx
ON conversation_agent_turn_attachments (artifact_version_id, turn_id);
