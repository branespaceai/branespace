-- Derived authority evidence survives removal of the conversation's graph.
CREATE TABLE private_conversation_deletions (
    conversation_id TEXT PRIMARY KEY,
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    conversation_event_id TEXT NOT NULL REFERENCES events(id),
    ownership_relation_id TEXT NOT NULL,
    ownership_event_id TEXT NOT NULL REFERENCES events(id),
    deletion_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    previous_revision INTEGER NOT NULL CHECK (previous_revision > 0),
    command_origin TEXT NOT NULL CHECK (command_origin IN ('local.cli', 'local.http', 'managed.http')),
    UNIQUE(conversation_id, deletion_event_id)
);
CREATE INDEX private_conversation_deletions_scope
ON private_conversation_deletions(principal_id, private_space_id, conversation_id);
