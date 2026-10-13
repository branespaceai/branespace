CREATE TABLE conversation_agent_sessions (
    conversation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    title_override nvarchar(160) COLLATE Latin1_General_100_BIN2_UTF8,
    archived TINYINT DEFAULT 0 NOT NULL CHECK (archived IN (0,1)),
    revision BIGINT NOT NULL CHECK (revision > 0),
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    latest_event_sequence BIGINT NOT NULL,
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_sequence) REFERENCES events(sequence),
    CHECK (DATALENGTH(conversation_id)<=72),
    CHECK (DATALENGTH(latest_event_id)<=72)
)
/
CREATE TABLE conversation_agent_turns (
    turn_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    conversation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    submitted_message_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    submitted_content_object_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    preset_id nvarchar(39) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    preset_revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    preset_display_name nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    agent_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    agent_provider_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    conversation_authority_agent_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    conversation_authority_agent_provider_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    web_presenter_session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    model_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    model_provider_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    model_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    execution_profile nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN (
        'queued','running','cancellation_requested','cancelled','completed','failed','outcome_unknown')),
    revision BIGINT NOT NULL CHECK (revision > 0),
    command_origin nvarchar(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (command_origin IN (
        'local.cli','local.http','remote.channel','managed.http')),
    claimed_generation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    agent_run_invocation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    run_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    move_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    output_message_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
    output_content_object_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8,
    accepted_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    accepted_event_sequence BIGINT NOT NULL,
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    latest_event_sequence BIGINT NOT NULL,
    reason_code nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    reason nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    started_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    terminal_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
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
    FOREIGN KEY (latest_event_sequence) REFERENCES events(sequence),
    CHECK (DATALENGTH(turn_id)<=72),
    CHECK (DATALENGTH(conversation_id)<=72),
    CHECK (DATALENGTH(submitted_message_id)<=72),
    CHECK (DATALENGTH(output_message_id)<=72),
    CHECK (DATALENGTH(accepted_event_id)<=72),
    CHECK (DATALENGTH(latest_event_id)<=72)
)
/
CREATE UNIQUE INDEX conversation_agent_turns_u1 ON conversation_agent_turns(submitted_message_id)
/
CREATE UNIQUE INDEX conversation_agent_turns_u2 ON conversation_agent_turns(output_message_id) WHERE output_message_id IS NOT NULL
/
CREATE UNIQUE INDEX conversation_agent_turns_u3 ON conversation_agent_turns(accepted_event_id)
/
CREATE UNIQUE INDEX conversation_agent_turns_u4 ON conversation_agent_turns(accepted_event_sequence)
/
CREATE INDEX conversation_turn_order_idx ON conversation_agent_turns (conversation_id,
    accepted_event_sequence)
/
CREATE INDEX conversation_turn_state_idx ON conversation_agent_turns (conversation_id,
    state,
    accepted_event_sequence)
/
CREATE UNIQUE INDEX conversation_turn_one_active_idx ON conversation_agent_turns(conversation_id,history_id) WHERE state IN ('queued','running','cancellation_requested')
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
CREATE TABLE conversation_agent_turn_attachments (
    turn_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    position BIGINT NOT NULL CHECK (position BETWEEN 1 AND 8),
    relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    artifact_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    artifact_version_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    content_object_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(content_object_id, '^[0-9a-f]{64}$', 'c')),
    display_name nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    media_type nvarchar(127) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    size_bytes BIGINT NOT NULL CHECK (size_bytes BETWEEN 0 AND 16777216),
    egress_confirmed TINYINT NOT NULL CHECK (egress_confirmed=1),
    PRIMARY KEY NONCLUSTERED (turn_id,position),
    FOREIGN KEY (turn_id) REFERENCES conversation_agent_turns(turn_id) ON DELETE CASCADE,
    FOREIGN KEY (relation_id) REFERENCES relations(id),
    FOREIGN KEY (artifact_id) REFERENCES branes(id),
    FOREIGN KEY (artifact_version_id) REFERENCES branes(id),
    CHECK (DATALENGTH(turn_id)<=72),
    CHECK (DATALENGTH(relation_id)<=72),
    CHECK (DATALENGTH(artifact_id)<=72),
    CHECK (DATALENGTH(artifact_version_id)<=72)
)
/
CREATE UNIQUE INDEX conversation_agent_turn_attachments_u1 ON conversation_agent_turn_attachments(relation_id)
/
CREATE UNIQUE INDEX conversation_agent_turn_attachments_u2 ON conversation_agent_turn_attachments(turn_id,artifact_version_id)
/
CREATE INDEX conversation_turn_attachment_version_idx
    ON conversation_agent_turn_attachments(artifact_version_id,turn_id)
/
