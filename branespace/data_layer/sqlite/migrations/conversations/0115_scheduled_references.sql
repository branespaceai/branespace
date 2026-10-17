-- Create live target references after the final turn table is installed.
CREATE UNIQUE INDEX schedule_turn_parent_key ON conversation_agent_turns(turn_id, conversation_id);
CREATE TABLE scheduled_conversation_refs (
    conversation_id TEXT PRIMARY KEY,
    creation_event_id TEXT NOT NULL,
    live_conversation_id TEXT,
    deletion_event_id TEXT,
    FOREIGN KEY(creation_event_id) REFERENCES events(id),
    FOREIGN KEY(live_conversation_id) REFERENCES conversation_agent_sessions(conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_conversation_id IS NOT NULL AND live_conversation_id = conversation_id AND deletion_event_id IS NULL)
        OR (live_conversation_id IS NULL AND deletion_event_id IS NOT NULL))
);
CREATE TABLE scheduled_turn_refs (
    turn_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    accepted_event_id TEXT NOT NULL,
    live_turn_id TEXT,
    deletion_event_id TEXT,
    UNIQUE(turn_id, conversation_id),
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id),
    FOREIGN KEY(accepted_event_id) REFERENCES events(id),
    FOREIGN KEY(live_turn_id, conversation_id) REFERENCES conversation_agent_turns(turn_id, conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_turn_id IS NOT NULL AND live_turn_id = turn_id AND deletion_event_id IS NULL)
        OR (live_turn_id IS NULL AND deletion_event_id IS NOT NULL))
);
