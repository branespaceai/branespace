-- Independent routing and scheduled submission owners share the caller's writer.
CREATE TABLE conversation_routing_attempts (
    attempt_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    conversation_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    request_key_digest VARCHAR2(71 BYTE) NOT NULL UNIQUE,
    state VARCHAR2(32 BYTE) NOT NULL,
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    turn_id VARCHAR2(36 BYTE) UNIQUE REFERENCES branes(id),
    latest_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT)
)
/
CREATE UNIQUE INDEX routing_active_conversation ON conversation_routing_attempts (
    CASE WHEN state IN ('reserved','classifying','selected','dispatching') THEN conversation_id END
)
/
CREATE TABLE scheduled_task_definitions (
    definition_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES events(id),
    schedule_id VARCHAR2(36 BYTE) NOT NULL,
    content_object_id VARCHAR2(64 BYTE) NOT NULL,
    UNIQUE(schedule_id, definition_id)
)
/
CREATE TABLE scheduled_occurrences (
    occurrence_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    definition_id VARCHAR2(36 BYTE) NOT NULL REFERENCES scheduled_task_definitions(definition_id),
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    due_at VARCHAR2(64 BYTE) NOT NULL,
    state VARCHAR2(15 BYTE) NOT NULL CHECK (state IN ('claimed','running','completed','failed','cancelled','outcome_unknown','skipped')),
    session_id VARCHAR2(36 BYTE),
    turn_id VARCHAR2(36 BYTE),
    reason CLOB,
    latest_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    UNIQUE (definition_id,due_at),
    CHECK(turn_id IS NULL OR session_id IS NOT NULL)
)
/
CREATE TABLE scheduled_tasks (
    schedule_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    definition_id VARCHAR2(36 BYTE) NOT NULL,
    state VARCHAR2(9 BYTE) NOT NULL CHECK (state IN ('active','paused','completed','missed','deleted')),
    next_at VARCHAR2(64 BYTE),
    conversation_id VARCHAR2(36 BYTE) REFERENCES branes(id),
    reason CLOB,
    latest_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    FOREIGN KEY(schedule_id, definition_id)
        REFERENCES scheduled_task_definitions(schedule_id, definition_id),
    CHECK (state<>'active' OR next_at IS NOT NULL)
)
/
CREATE INDEX scheduled_occurrence_session ON scheduled_occurrences(session_id)
/
CREATE INDEX scheduled_current_time ON scheduled_tasks(next_at,schedule_id)
/
CREATE INDEX scheduled_occurrence_turn ON scheduled_occurrences(turn_id)
/
