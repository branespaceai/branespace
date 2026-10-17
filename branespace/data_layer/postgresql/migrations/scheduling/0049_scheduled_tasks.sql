CREATE TABLE scheduled_tasks (
    schedule_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    revision BIGINT NOT NULL CHECK (revision > 0),
    definition_id TEXT COLLATE "C" NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('active','paused','completed','missed','deleted')),
    next_at TEXT COLLATE "C", conversation_id TEXT COLLATE "C", reason TEXT,
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    FOREIGN KEY(schedule_id, definition_id)
        REFERENCES scheduled_task_definitions(schedule_id, definition_id),
    CHECK (state != 'active' OR next_at IS NOT NULL)
);
CREATE INDEX scheduled_current_time ON scheduled_tasks(next_at, schedule_id);
CREATE INDEX scheduled_occurrence_turn ON scheduled_occurrences(turn_id);
CREATE INDEX scheduled_canonical_identity ON events (
    event_type, ((payload_json::jsonb->>'schedule_id') COLLATE "C"), sequence
) WHERE event_type IN ('kernel.scheduling.schedule','kernel.scheduling.definition');
CREATE INDEX scheduled_canonical_occurrence ON events (
    event_type, ((payload_json::jsonb->>'occurrence_id') COLLATE "C"), sequence
) WHERE event_type = 'kernel.scheduling.occurrence';

-- Scheduling retains only content-free deleted target references.
ALTER TABLE conversation_agent_turns ADD CONSTRAINT schedule_turn_parent_key UNIQUE(turn_id, conversation_id);
ALTER TABLE private_conversation_deletions ADD CONSTRAINT schedule_deletion_parent_key UNIQUE(conversation_id, deletion_event_id);
CREATE TABLE scheduled_conversation_refs (
    conversation_id TEXT COLLATE "C" PRIMARY KEY,
    creation_event_id TEXT COLLATE "C" NOT NULL,
    live_conversation_id TEXT COLLATE "C",
    deletion_event_id TEXT COLLATE "C",
    FOREIGN KEY(creation_event_id) REFERENCES events(id),
    FOREIGN KEY(live_conversation_id) REFERENCES conversation_agent_sessions(conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_conversation_id IS NOT NULL AND live_conversation_id = conversation_id AND deletion_event_id IS NULL)
        OR (live_conversation_id IS NULL AND deletion_event_id IS NOT NULL))
);
CREATE TABLE scheduled_turn_refs (
    turn_id TEXT COLLATE "C" PRIMARY KEY,
    conversation_id TEXT COLLATE "C" NOT NULL,
    accepted_event_id TEXT COLLATE "C" NOT NULL,
    live_turn_id TEXT COLLATE "C",
    deletion_event_id TEXT COLLATE "C",
    UNIQUE(turn_id, conversation_id),
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id),
    FOREIGN KEY(accepted_event_id) REFERENCES events(id),
    FOREIGN KEY(live_turn_id, conversation_id) REFERENCES conversation_agent_turns(turn_id, conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_turn_id IS NOT NULL AND live_turn_id = turn_id AND deletion_event_id IS NULL)
        OR (live_turn_id IS NULL AND deletion_event_id IS NOT NULL))
);
ALTER TABLE scheduled_tasks ADD CONSTRAINT scheduled_conversation_fk
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id);
ALTER TABLE scheduled_occurrences ADD CONSTRAINT occurrence_conversation_fk
    FOREIGN KEY(session_id) REFERENCES scheduled_conversation_refs(conversation_id);
ALTER TABLE scheduled_occurrences ADD CONSTRAINT occurrence_turn_parent_fk
    FOREIGN KEY(turn_id, session_id) REFERENCES scheduled_turn_refs(turn_id, conversation_id);
