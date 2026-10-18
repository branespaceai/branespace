-- Conversation metadata, durable turn projections and sealed attachment selectors.
-- Complete startup admission and execution authority remain with their own owners.
CREATE TABLE conversation_agent_sessions (
    conversation_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES branes(id),
    title_override VARCHAR2(160 BYTE),
    archived NUMBER(1) DEFAULT 0 NOT NULL CHECK (archived IN (0,1)),
    revision NUMBER(19) NOT NULL CHECK (revision > 0),
    latest_event_id VARCHAR2(36 CHAR) NOT NULL REFERENCES events(id),
    latest_event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    created_at VARCHAR2(24 BYTE) NOT NULL,
    updated_at VARCHAR2(24 BYTE) NOT NULL
)
/
CREATE TABLE conversation_agent_turns (
    turn_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES branes(id),
    conversation_id VARCHAR2(36 CHAR) NOT NULL REFERENCES branes(id),
    submitted_message_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    submitted_content_object_id VARCHAR2(64 BYTE) NOT NULL,
    preset_id VARCHAR2(39 BYTE) NOT NULL,
    preset_revision VARCHAR2(36 BYTE) NOT NULL,
    preset_display_name VARCHAR2(128 BYTE) NOT NULL,
    agent_provider_id VARCHAR2(255 BYTE) NOT NULL,
    agent_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL,
    conversation_authority_agent_provider_id VARCHAR2(255 BYTE) NOT NULL,
    conversation_authority_agent_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL,
    web_presenter_session_id VARCHAR2(36 CHAR),
    model_provider_id VARCHAR2(255 BYTE) NOT NULL,
    model_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL,
    model_id VARCHAR2(255 BYTE) NOT NULL,
    execution_profile VARCHAR2(255 BYTE) NOT NULL,
    state VARCHAR2(24 BYTE) NOT NULL CHECK (state IN (
        'queued','running','cancellation_requested','cancelled','completed','failed','outcome_unknown')),
    revision NUMBER(19) NOT NULL CHECK (revision > 0),
    command_origin VARCHAR2(16 BYTE) NOT NULL CHECK (command_origin IN (
        'local.cli','local.http','remote.channel','managed.http')),
    claimed_generation_id VARCHAR2(36 CHAR),
    agent_run_invocation_id VARCHAR2(36 CHAR),
    job_id VARCHAR2(36 BYTE) REFERENCES jobs(id),
    run_id VARCHAR2(36 BYTE) REFERENCES runs(id),
    move_id VARCHAR2(36 BYTE) REFERENCES moves(id),
    output_message_id VARCHAR2(36 CHAR) UNIQUE REFERENCES branes(id),
    output_content_object_id VARCHAR2(64 BYTE),
    accepted_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    accepted_event_sequence NUMBER(19) NOT NULL UNIQUE REFERENCES events(sequence),
    latest_event_id VARCHAR2(36 CHAR) NOT NULL REFERENCES events(id),
    latest_event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    reason_code VARCHAR2(64 BYTE) NOT NULL,
    reason VARCHAR2(256 BYTE) NOT NULL,
    created_at VARCHAR2(24 BYTE) NOT NULL,
    updated_at VARCHAR2(24 BYTE) NOT NULL,
    started_at VARCHAR2(24 BYTE),
    terminal_at VARCHAR2(24 BYTE),
    history_id VARCHAR2(36 CHAR) NOT NULL,
    CHECK (latest_event_sequence >= accepted_event_sequence),
    CHECK (updated_at >= created_at AND (started_at IS NULL OR started_at >= created_at)
        AND (terminal_at IS NULL OR terminal_at >= COALESCE(started_at,created_at)))
)
/
CREATE INDEX conversation_turn_order_idx ON conversation_agent_turns(conversation_id,accepted_event_sequence)
/
CREATE INDEX conversation_turn_state_idx ON conversation_agent_turns(conversation_id,state,accepted_event_sequence)
/
CREATE UNIQUE INDEX conversation_turn_one_active_idx ON conversation_agent_turns (
    CASE WHEN state IN ('queued','running','cancellation_requested') THEN conversation_id END,
    CASE WHEN state IN ('queued','running','cancellation_requested') THEN history_id END
)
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
CREATE OR REPLACE TRIGGER turn_history_cohort_guard
BEFORE INSERT OR UPDATE ON conversation_agent_turns
FOR EACH ROW
DECLARE
    matches NUMBER;
BEGIN
    IF UPDATING AND :NEW.history_id <> :OLD.history_id THEN
        RAISE_APPLICATION_ERROR(-20011, 'Turn history is immutable');
    END IF;
    SELECT COUNT(*) INTO matches FROM events e
    WHERE e.id=:NEW.accepted_event_id AND e.sequence=:NEW.accepted_event_sequence
        AND e.event_type='kernel.conversation.turn.accepted' AND e.source='kernel.conversation.runtime'
        AND JSON_EXISTS(e.payload_json, '$?(@.turn_id.type() == "string" && @.conversation_id.type() == "string")')
        AND JSON_VALUE(e.payload_json, '$.turn_id' RETURNING VARCHAR2(36) NULL ON ERROR)=:NEW.turn_id
        AND JSON_VALUE(e.payload_json, '$.conversation_id' RETURNING VARCHAR2(36) NULL ON ERROR)=:NEW.conversation_id
        AND CASE WHEN JSON_EXISTS(e.payload_json, '$.managed')
            THEN JSON_VALUE(e.payload_json, '$.managed.history_id' RETURNING VARCHAR2(36) NULL ON ERROR)
            ELSE (SELECT history_id FROM core_storage_identity WHERE singleton=1) END = :NEW.history_id;
    IF matches <> 1 THEN
        RAISE_APPLICATION_ERROR(-20012, 'Turn history requires canonical acceptance');
    END IF;
END;
/
CREATE TABLE conversation_agent_turn_attachments (
    turn_id VARCHAR2(36 BYTE) NOT NULL REFERENCES conversation_agent_turns(turn_id) ON DELETE CASCADE,
    position NUMBER(2) NOT NULL CHECK (position BETWEEN 1 AND 8),
    relation_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES relations(id),
    artifact_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    artifact_version_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    content_object_id VARCHAR2(64 BYTE) NOT NULL CHECK (REGEXP_LIKE(content_object_id, '^[0-9a-f]{64}$', 'c')),
    display_name VARCHAR2(255 BYTE) NOT NULL,
    media_type VARCHAR2(127 BYTE) NOT NULL,
    size_bytes NUMBER(10) NOT NULL CHECK (size_bytes BETWEEN 0 AND 16777216),
    egress_confirmed NUMBER(1) NOT NULL CHECK (egress_confirmed=1),
    PRIMARY KEY (turn_id,position),
    CONSTRAINT conversation_turn_version_uk UNIQUE (turn_id,artifact_version_id)
)
/
CREATE INDEX conversation_turn_attachment_version_idx
    ON conversation_agent_turn_attachments(artifact_version_id,turn_id)
/
