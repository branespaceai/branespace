CREATE TABLE conversation_routing_attempts (
    attempt_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    conversation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    request_key_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>0),
    turn_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    FOREIGN KEY (attempt_id) REFERENCES branes(id),
    FOREIGN KEY (conversation_id) REFERENCES branes(id),
    FOREIGN KEY (turn_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(attempt_id)<=72),
    CHECK (DATALENGTH(conversation_id)<=72),
    CHECK (DATALENGTH(turn_id)<=72),
    CHECK (DATALENGTH(latest_event_id)<=72)
)
/
CREATE UNIQUE INDEX conversation_routing_attempts_u1 ON conversation_routing_attempts(request_key_digest)
/
CREATE UNIQUE INDEX conversation_routing_attempts_u2 ON conversation_routing_attempts(turn_id) WHERE turn_id IS NOT NULL
/
CREATE UNIQUE INDEX routing_active_conversation ON conversation_routing_attempts(conversation_id) WHERE state IN ('reserved','classifying','selected','dispatching')
/
CREATE TABLE scheduled_task_definitions (
    definition_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    schedule_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(schedule_id)<=72),
    content_object_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    UNIQUE NONCLUSTERED (schedule_id, definition_id),
    FOREIGN KEY (definition_id) REFERENCES events(id),
    CHECK (DATALENGTH(definition_id)<=72)
)
/
CREATE TABLE scheduled_occurrences (
    occurrence_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(occurrence_id)<=72),
    definition_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>0),
    due_at nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(15) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('claimed','running','completed','failed','cancelled','outcome_unknown','skipped')),
    session_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(session_id)<=72),
    turn_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    reason nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (occurrence_id) REFERENCES branes(id),
    CHECK(turn_id IS NULL OR session_id IS NOT NULL),
    FOREIGN KEY (definition_id) REFERENCES scheduled_task_definitions(definition_id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(definition_id)<=72),
    CHECK (DATALENGTH(latest_event_id)<=72)
)
/
CREATE UNIQUE INDEX scheduled_occurrences_u1 ON scheduled_occurrences(definition_id,due_at)
/
CREATE TABLE scheduled_tasks (
    schedule_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    revision BIGINT NOT NULL CHECK (revision>0),
    definition_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('active','paused','completed','missed','deleted')),
    next_at nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8,
    conversation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
    reason nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY(schedule_id, definition_id)
        REFERENCES scheduled_task_definitions(schedule_id, definition_id),
    CHECK (state<>'active' OR next_at IS NOT NULL),
    FOREIGN KEY (schedule_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(schedule_id)<=72),
    CHECK (DATALENGTH(definition_id)<=72),
    CHECK (DATALENGTH(conversation_id)<=72),
    CHECK (DATALENGTH(latest_event_id)<=72)
)
/
CREATE INDEX scheduled_occurrence_session ON scheduled_occurrences (session_id)
/
CREATE INDEX scheduled_current_time ON scheduled_tasks (next_at,
    schedule_id)
/
CREATE INDEX scheduled_occurrence_turn ON scheduled_occurrences (turn_id)
/
