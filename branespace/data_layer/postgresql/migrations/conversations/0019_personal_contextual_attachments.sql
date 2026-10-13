-- Personal history-contextual turns retain exact confirmed attachment selectors.
ALTER TABLE conversation_agent_turns
    DROP CONSTRAINT conversation_agent_turns_execution_profile_check;
ALTER TABLE conversation_agent_turns ADD CONSTRAINT conversation_agent_turns_execution_profile_check
    CHECK (execution_profile IN (
        'agent.run.single_move.model_only.v1',
        'agent.run.single_move.conversation_history.model_only.v1',
        'agent.run.single_move.conversation_history.contextual.v1'
    ));

CREATE TABLE conversation_agent_turn_attachments (
    turn_id TEXT NOT NULL REFERENCES conversation_agent_turns(turn_id) ON DELETE CASCADE
        CHECK (length(turn_id) = 36),
    position BIGINT NOT NULL CHECK (position BETWEEN 1 AND 8),
    relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id) CHECK (length(relation_id) = 36),
    artifact_id TEXT NOT NULL REFERENCES branes(id) CHECK (length(artifact_id) = 36),
    artifact_version_id TEXT NOT NULL REFERENCES branes(id) CHECK (length(artifact_version_id) = 36),
    content_object_id TEXT NOT NULL CHECK (content_object_id ~ '^[0-9a-f]{64}$'),
    display_name TEXT NOT NULL CHECK (
        octet_length(display_name) BETWEEN 1 AND 255 AND display_name = btrim(display_name)
    ),
    media_type TEXT NOT NULL CHECK (
        octet_length(media_type) BETWEEN 1 AND 127 AND media_type = btrim(media_type)
    ),
    size_bytes BIGINT NOT NULL CHECK (size_bytes BETWEEN 0 AND 16777216),
    egress_confirmed BIGINT NOT NULL CHECK (egress_confirmed = 1),
    PRIMARY KEY (turn_id, position),
    UNIQUE (turn_id, artifact_version_id)
);

CREATE INDEX conversation_agent_turn_attachments_version_idx
ON conversation_agent_turn_attachments (artifact_version_id, turn_id);
