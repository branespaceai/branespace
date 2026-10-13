-- Derived private deletion evidence; never a replacement conversation graph.
CREATE TABLE private_conversation_deletions (
    conversation_id TEXT COLLATE "C" PRIMARY KEY,
    principal_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    private_space_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    conversation_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    ownership_relation_id TEXT COLLATE "C" NOT NULL,
    ownership_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    deletion_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    previous_revision BIGINT NOT NULL CHECK (previous_revision > 0),
    command_origin TEXT NOT NULL CHECK (command_origin IN ('local.cli', 'local.http', 'managed.http'))
);
CREATE INDEX private_conversation_deletions_scope
ON private_conversation_deletions(principal_id, private_space_id, conversation_id);
CREATE TABLE conversation_agent_session_content_deletions (
    session_id TEXT COLLATE "C" NOT NULL,
    content_object_id TEXT COLLATE "C" NOT NULL CHECK (content_object_id ~ '^[0-9a-f]{64}$'),
    deletion_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (session_id, content_object_id)
);
CREATE INDEX conversation_content_deletions_created
ON conversation_agent_session_content_deletions(created_at, session_id, content_object_id);
