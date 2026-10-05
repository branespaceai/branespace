-- Definitions and occurrences are separate event-backed 3NF projections.
-- Calendar and instruction content is an immutable content-addressed object.
CREATE TABLE scheduled_task_definitions (
    definition_id TEXT PRIMARY KEY REFERENCES events(id),
    schedule_id TEXT NOT NULL,
    content_object_id TEXT NOT NULL
);
CREATE INDEX scheduled_definition_parent ON scheduled_task_definitions(schedule_id);
CREATE TABLE scheduled_tasks (
    schedule_id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL CHECK(revision > 0),
    definition_id TEXT NOT NULL REFERENCES scheduled_task_definitions(definition_id),
    state TEXT NOT NULL CHECK(state IN ('active','paused','completed','missed','deleted')),
    next_at TEXT,
    conversation_id TEXT,
    reason TEXT,
    latest_event_id TEXT NOT NULL REFERENCES events(id)
);
CREATE INDEX scheduled_tasks_due ON scheduled_tasks(state, next_at);
CREATE TABLE scheduled_occurrences (
    occurrence_id TEXT PRIMARY KEY,
    definition_id TEXT NOT NULL REFERENCES scheduled_task_definitions(definition_id),
    revision INTEGER NOT NULL CHECK(revision > 0),
    due_at TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('claimed','running','completed','failed','cancelled','outcome_unknown','skipped')),
    session_id TEXT,
    turn_id TEXT,
    reason TEXT,
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    UNIQUE(definition_id, due_at)
);
CREATE INDEX scheduled_occurrence_state ON scheduled_occurrences(state);

CREATE INDEX ix_scheduled_events_schedule
ON events(json_extract(payload_json, '$.schedule_id'), sequence)
WHERE source = 'kernel.scheduling' AND event_type = 'kernel.scheduling.schedule';
CREATE INDEX ix_scheduled_events_occurrence
ON events(json_extract(payload_json, '$.occurrence_id'), sequence)
WHERE source = 'kernel.scheduling' AND event_type = 'kernel.scheduling.occurrence';
