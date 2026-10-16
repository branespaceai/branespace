-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE conversation_routing_attempts (
    attempt_id VARCHAR(36) PRIMARY KEY,
    conversation_id VARCHAR(36) NOT NULL,
    request_key_digest VARCHAR(71) NOT NULL UNIQUE,
    state VARCHAR(32) NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>0),
    turn_id VARCHAR(36) UNIQUE,
    latest_event_id VARCHAR(36) NOT NULL,
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    FOREIGN KEY (attempt_id) REFERENCES branes(id),
    FOREIGN KEY (conversation_id) REFERENCES branes(id),
    FOREIGN KEY (turn_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX routing_active_conversation ON conversation_routing_attempts ((CASE WHEN state IN ('reserved','classifying','selected','dispatching') THEN conversation_id END))
/
CREATE TABLE scheduled_task_definitions (
    definition_id VARCHAR(36) PRIMARY KEY,
    schedule_id VARCHAR(36) NOT NULL,
    content_object_id VARCHAR(64) NOT NULL,
    UNIQUE (schedule_id, definition_id),
    FOREIGN KEY (definition_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE scheduled_occurrences (
    occurrence_id VARCHAR(36) PRIMARY KEY,
    definition_id VARCHAR(36) NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>0),
    due_at VARCHAR(64) NOT NULL,
    state VARCHAR(15) NOT NULL CHECK (state IN ('claimed','running','completed','failed','cancelled','outcome_unknown','skipped')),
    session_id VARCHAR(36),
    turn_id VARCHAR(36),
    reason LONGTEXT,
    latest_event_id VARCHAR(36) NOT NULL,
    UNIQUE (definition_id,due_at),
    FOREIGN KEY (occurrence_id) REFERENCES branes(id),
    CHECK(turn_id IS NULL OR session_id IS NOT NULL),
    FOREIGN KEY (definition_id) REFERENCES scheduled_task_definitions(definition_id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE scheduled_tasks (
    schedule_id VARCHAR(36) PRIMARY KEY,
    revision BIGINT NOT NULL CHECK (revision>0),
    definition_id VARCHAR(36) NOT NULL,
    state VARCHAR(9) NOT NULL CHECK (state IN ('active','paused','completed','missed','deleted')),
    next_at VARCHAR(64),
    conversation_id VARCHAR(36),
    reason LONGTEXT,
    latest_event_id VARCHAR(36) NOT NULL,
    FOREIGN KEY(schedule_id, definition_id)
        REFERENCES scheduled_task_definitions(schedule_id, definition_id),
    CHECK (state<>'active' OR next_at IS NOT NULL),
    FOREIGN KEY (schedule_id) REFERENCES branes(id),
    FOREIGN KEY (conversation_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX scheduled_occurrence_session ON scheduled_occurrences (session_id)
/
CREATE INDEX scheduled_current_time ON scheduled_tasks (next_at,
    schedule_id)
/
CREATE INDEX scheduled_occurrence_turn ON scheduled_occurrences (turn_id)
/
