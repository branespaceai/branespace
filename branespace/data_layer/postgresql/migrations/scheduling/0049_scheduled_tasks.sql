CREATE TABLE scheduled_tasks (
    schedule_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    revision BIGINT NOT NULL CHECK (revision > 0),
    definition_id TEXT COLLATE "C" NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('active','paused','completed','missed','deleted')),
    next_at TEXT COLLATE "C", conversation_id TEXT COLLATE "C" REFERENCES branes(id), reason TEXT,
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
