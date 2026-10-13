-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE conversation_agent_sessions (
    conversation_id VARCHAR(36) PRIMARY KEY,
    title_override VARCHAR(160),
    archived TINYINT DEFAULT 0 NOT NULL CHECK (archived IN (0,1)),
    revision BIGINT NOT NULL CHECK (revision > 0),
    latest_event_id VARCHAR(36) NOT NULL,
    latest_event_sequence BIGINT NOT NULL,
    created_at VARCHAR(24) NOT NULL,
    updated_at VARCHAR(24) NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE conversation_agent_turns (
    turn_id VARCHAR(36) PRIMARY KEY,
    conversation_id VARCHAR(36) NOT NULL,
    submitted_message_id VARCHAR(36) NOT NULL UNIQUE,
    submitted_content_object_id VARCHAR(64) NOT NULL,
    preset_id VARCHAR(39) NOT NULL,
    preset_revision VARCHAR(36) NOT NULL,
    preset_display_name VARCHAR(128) NOT NULL,
    agent_provider_id VARCHAR(255) NOT NULL,
    agent_provider_plugin_id VARCHAR(255) NOT NULL,
    conversation_authority_agent_provider_id VARCHAR(255) NOT NULL,
    conversation_authority_agent_provider_plugin_id VARCHAR(255) NOT NULL,
    web_presenter_session_id VARCHAR(36),
    model_provider_id VARCHAR(255) NOT NULL,
    model_provider_plugin_id VARCHAR(255) NOT NULL,
    model_id VARCHAR(255) NOT NULL,
    execution_profile VARCHAR(255) NOT NULL,
    state VARCHAR(24) NOT NULL CHECK (state IN (
        'queued','running','cancellation_requested','cancelled','completed','failed','outcome_unknown')),
    revision BIGINT NOT NULL CHECK (revision > 0),
    command_origin VARCHAR(16) NOT NULL CHECK (command_origin IN (
        'local.cli','local.http','remote.channel','managed.http')),
    claimed_generation_id VARCHAR(36),
    agent_run_invocation_id VARCHAR(36),
    job_id VARCHAR(36),
    run_id VARCHAR(36),
    move_id VARCHAR(36),
    output_message_id VARCHAR(36) UNIQUE,
    output_content_object_id VARCHAR(64),
    accepted_event_id VARCHAR(36) NOT NULL UNIQUE,
    accepted_event_sequence BIGINT NOT NULL UNIQUE,
    latest_event_id VARCHAR(36) NOT NULL,
    latest_event_sequence BIGINT NOT NULL,
    reason_code VARCHAR(64) NOT NULL,
    reason VARCHAR(256) NOT NULL,
    created_at VARCHAR(24) NOT NULL,
    updated_at VARCHAR(24) NOT NULL,
    started_at VARCHAR(24),
    terminal_at VARCHAR(24),
    history_id VARCHAR(36) NOT NULL,
    CHECK (latest_event_sequence >= accepted_event_sequence),
    CHECK (updated_at >= created_at AND (started_at IS NULL OR started_at >= created_at)
        AND (terminal_at IS NULL OR terminal_at >= COALESCE(started_at,created_at))),
    FOREIGN KEY (turn_id) REFERENCES branes(id),
    FOREIGN KEY (conversation_id) REFERENCES branes(id),
    FOREIGN KEY (submitted_message_id) REFERENCES branes(id),
    FOREIGN KEY (job_id) REFERENCES jobs(id),
    FOREIGN KEY (run_id) REFERENCES runs(id),
    FOREIGN KEY (move_id) REFERENCES moves(id),
    FOREIGN KEY (output_message_id) REFERENCES branes(id),
    FOREIGN KEY (accepted_event_id) REFERENCES events(id),
    FOREIGN KEY (accepted_event_sequence) REFERENCES events(sequence),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX conversation_turn_order_idx ON conversation_agent_turns (conversation_id,
    accepted_event_sequence)
/
CREATE INDEX conversation_turn_state_idx ON conversation_agent_turns (conversation_id,
    state,
    accepted_event_sequence)
/
CREATE UNIQUE INDEX conversation_turn_one_active_idx ON conversation_agent_turns ((CASE WHEN state IN ('queued','running','cancellation_requested') THEN conversation_id END),
    (CASE WHEN state IN ('queued','running','cancellation_requested') THEN history_id END))
/
CREATE INDEX conversation_turn_cohort_sequence
    ON conversation_agent_turns(conversation_id,history_id,accepted_event_sequence)
/
ALTER TABLE conversation_agent_turns ADD CHECK (
    (state='queued' AND claimed_generation_id IS NULL AND agent_run_invocation_id IS NULL
        AND job_id IS NULL AND run_id IS NULL AND move_id IS NULL AND output_message_id IS NULL
        AND output_content_object_id IS NULL AND started_at IS NULL AND terminal_at IS NULL)
    OR (state IN ('running','cancellation_requested') AND claimed_generation_id IS NOT NULL
        AND output_message_id IS NULL AND output_content_object_id IS NULL
        AND started_at IS NOT NULL AND terminal_at IS NULL)
    OR (state='completed' AND claimed_generation_id IS NOT NULL AND agent_run_invocation_id IS NOT NULL
        AND job_id IS NOT NULL AND run_id IS NOT NULL AND move_id IS NOT NULL
        AND output_message_id IS NOT NULL AND output_content_object_id IS NOT NULL
        AND started_at IS NOT NULL AND terminal_at IS NOT NULL)
    OR (state IN ('failed','outcome_unknown') AND claimed_generation_id IS NOT NULL
        AND output_message_id IS NULL AND output_content_object_id IS NULL
        AND started_at IS NOT NULL AND terminal_at IS NOT NULL)
    OR (state='cancelled' AND output_message_id IS NULL AND output_content_object_id IS NULL
        AND terminal_at IS NOT NULL AND ((claimed_generation_id IS NULL AND started_at IS NULL)
            OR (claimed_generation_id IS NOT NULL AND started_at IS NOT NULL)))
)
/
CREATE TRIGGER turn_history_cohort_guard_ins BEFORE INSERT ON conversation_agent_turns FOR EACH ROW
BEGIN
DECLARE matches BIGINT;

    IF FALSE AND NEW.history_id <> NEW.history_id THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20011,MESSAGE_TEXT='Turn history is immutable';
    END IF;
    SELECT COUNT(*) INTO matches FROM events e
    WHERE e.id=NEW.accepted_event_id AND e.sequence=NEW.accepted_event_sequence
        AND e.event_type='kernel.conversation.turn.accepted' AND e.source='kernel.conversation.runtime'
        AND ((CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin)) END)='string')
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.turn_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.conversation_id
        AND CASE WHEN (JSON_CONTAINS_PATH(e.payload_json,'one','$.managed')=1)
            THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.managed.history_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.managed.history_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.managed.history_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.managed.history_id')) COLLATE utf8mb4_0900_bin) END END)
            ELSE (SELECT history_id FROM core_storage_identity WHERE singleton=1) END = NEW.history_id;
    IF matches <> 1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20012,MESSAGE_TEXT='Turn history requires canonical acceptance';
    END IF;
END
/
CREATE TRIGGER turn_history_cohort_guard_upd BEFORE UPDATE ON conversation_agent_turns FOR EACH ROW
BEGIN
DECLARE matches BIGINT;

    IF TRUE AND NEW.history_id <> OLD.history_id THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20011,MESSAGE_TEXT='Turn history is immutable';
    END IF;
    SELECT COUNT(*) INTO matches FROM events e
    WHERE e.id=NEW.accepted_event_id AND e.sequence=NEW.accepted_event_sequence
        AND e.event_type='kernel.conversation.turn.accepted' AND e.source='kernel.conversation.runtime'
        AND ((CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin)) END)='string')
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.turn_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.conversation_id
        AND CASE WHEN (JSON_CONTAINS_PATH(e.payload_json,'one','$.managed')=1)
            THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.managed.history_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.managed.history_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.managed.history_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.managed.history_id')) COLLATE utf8mb4_0900_bin) END END)
            ELSE (SELECT history_id FROM core_storage_identity WHERE singleton=1) END = NEW.history_id;
    IF matches <> 1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20012,MESSAGE_TEXT='Turn history requires canonical acceptance';
    END IF;
END
/
CREATE TABLE conversation_agent_turn_attachments (
    turn_id VARCHAR(36) NOT NULL,
    position BIGINT NOT NULL CHECK (position BETWEEN 1 AND 8),
    relation_id VARCHAR(36) NOT NULL UNIQUE,
    artifact_id VARCHAR(36) NOT NULL,
    artifact_version_id VARCHAR(36) NOT NULL,
    content_object_id VARCHAR(64) NOT NULL CHECK (REGEXP_LIKE(content_object_id, '^[0-9a-f]{64}$', 'c')),
    display_name VARCHAR(255) NOT NULL,
    media_type VARCHAR(127) NOT NULL,
    size_bytes BIGINT NOT NULL CHECK (size_bytes BETWEEN 0 AND 16777216),
    egress_confirmed TINYINT NOT NULL CHECK (egress_confirmed=1),
    PRIMARY KEY (turn_id,position),
    UNIQUE (turn_id,artifact_version_id),
    FOREIGN KEY (turn_id) REFERENCES conversation_agent_turns(turn_id) ON DELETE CASCADE,
    FOREIGN KEY (relation_id) REFERENCES relations(id),
    FOREIGN KEY (artifact_id) REFERENCES branes(id),
    FOREIGN KEY (artifact_version_id) REFERENCES branes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX conversation_turn_attachment_version_idx
    ON conversation_agent_turn_attachments(artifact_version_id,turn_id)
/
