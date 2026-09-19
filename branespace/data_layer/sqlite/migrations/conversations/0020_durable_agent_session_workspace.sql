ALTER TABLE conversation_agent_turns RENAME TO conversation_agent_turns_v1;

CREATE TABLE conversation_agent_turns (
    turn_id TEXT PRIMARY KEY REFERENCES branes(id) CHECK (
        typeof(turn_id) = 'text' AND length(turn_id) = 36
    ),
    conversation_id TEXT NOT NULL REFERENCES branes(id) CHECK (
        typeof(conversation_id) = 'text' AND length(conversation_id) = 36
    ),
    submitted_message_id TEXT NOT NULL UNIQUE REFERENCES branes(id) CHECK (
        typeof(submitted_message_id) = 'text' AND length(submitted_message_id) = 36
    ),
    submitted_content_object_id TEXT NOT NULL CHECK (
        typeof(submitted_content_object_id) = 'text'
        AND length(submitted_content_object_id) = 64
        AND submitted_content_object_id NOT GLOB '*[^0123456789abcdef]*'
    ),
    preset_id TEXT NOT NULL CHECK (
        typeof(preset_id) = 'text'
        AND length(preset_id) = 39
        AND substr(preset_id, 1, 7) = 'preset_'
        AND substr(preset_id, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    preset_revision TEXT NOT NULL CHECK (
        typeof(preset_revision) = 'text'
        AND length(preset_revision) = 36
        AND substr(preset_revision, 1, 4) = 'rev_'
        AND substr(preset_revision, 5) NOT GLOB '*[^0123456789abcdef]*'
    ),
    preset_display_name TEXT NOT NULL CHECK (
        typeof(preset_display_name) = 'text'
        AND length(CAST(preset_display_name AS BLOB)) BETWEEN 1 AND 128
        AND preset_display_name = trim(preset_display_name)
        AND instr(preset_display_name, char(0)) = 0
    ),
    agent_provider_id TEXT NOT NULL CHECK (
        typeof(agent_provider_id) = 'text'
        AND length(CAST(agent_provider_id AS BLOB)) BETWEEN 1 AND 255
        AND agent_provider_id = trim(agent_provider_id)
        AND instr(agent_provider_id, char(0)) = 0
    ),
    agent_provider_plugin_id TEXT NOT NULL CHECK (
        typeof(agent_provider_plugin_id) = 'text'
        AND length(CAST(agent_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
        AND agent_provider_plugin_id = trim(agent_provider_plugin_id)
        AND instr(agent_provider_plugin_id, char(0)) = 0
    ),
    model_provider_id TEXT NOT NULL CHECK (
        typeof(model_provider_id) = 'text'
        AND length(CAST(model_provider_id AS BLOB)) BETWEEN 1 AND 255
        AND model_provider_id = trim(model_provider_id)
        AND instr(model_provider_id, char(0)) = 0
    ),
    model_provider_plugin_id TEXT NOT NULL CHECK (
        typeof(model_provider_plugin_id) = 'text'
        AND length(CAST(model_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
        AND model_provider_plugin_id = trim(model_provider_plugin_id)
        AND instr(model_provider_plugin_id, char(0)) = 0
    ),
    model_id TEXT NOT NULL CHECK (
        typeof(model_id) = 'text'
        AND length(CAST(model_id AS BLOB)) BETWEEN 1 AND 255
        AND model_id = trim(model_id)
        AND instr(model_id, char(0)) = 0
    ),
    state TEXT NOT NULL CHECK (
        state IN (
            'queued', 'running', 'cancellation_requested', 'cancelled',
            'completed', 'failed', 'outcome_unknown'
        )
    ),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision >= 1),
    command_origin TEXT NOT NULL CHECK (command_origin IN ('local.cli', 'local.http')),
    claimed_generation_id TEXT CHECK (
        claimed_generation_id IS NULL
        OR (typeof(claimed_generation_id) = 'text' AND length(claimed_generation_id) = 36)
    ),
    agent_run_invocation_id TEXT CHECK (
        agent_run_invocation_id IS NULL
        OR (typeof(agent_run_invocation_id) = 'text' AND length(agent_run_invocation_id) = 36)
    ),
    job_id TEXT REFERENCES jobs(id) CHECK (
        job_id IS NULL OR (typeof(job_id) = 'text' AND length(job_id) = 36)
    ),
    run_id TEXT REFERENCES runs(id) CHECK (
        run_id IS NULL OR (typeof(run_id) = 'text' AND length(run_id) = 36)
    ),
    move_id TEXT REFERENCES moves(id) CHECK (
        move_id IS NULL OR (typeof(move_id) = 'text' AND length(move_id) = 36)
    ),
    output_message_id TEXT UNIQUE REFERENCES branes(id) CHECK (
        output_message_id IS NULL
        OR (typeof(output_message_id) = 'text' AND length(output_message_id) = 36)
    ),
    output_content_object_id TEXT CHECK (
        output_content_object_id IS NULL
        OR (
            typeof(output_content_object_id) = 'text'
            AND length(output_content_object_id) = 64
            AND output_content_object_id NOT GLOB '*[^0123456789abcdef]*'
        )
    ),
    accepted_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    accepted_event_sequence INTEGER NOT NULL UNIQUE CHECK (
        typeof(accepted_event_sequence) = 'integer' AND accepted_event_sequence >= 1
    ),
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    latest_event_sequence INTEGER NOT NULL CHECK (
        typeof(latest_event_sequence) = 'integer'
        AND latest_event_sequence >= accepted_event_sequence
    ),
    reason_code TEXT NOT NULL CHECK (
        typeof(reason_code) = 'text'
        AND length(reason_code) BETWEEN 1 AND 64
        AND reason_code NOT GLOB '*[^a-z0-9_]*'
    ),
    reason TEXT NOT NULL CHECK (
        typeof(reason) = 'text'
        AND length(CAST(reason AS BLOB)) BETWEEN 1 AND 256
        AND reason = trim(reason)
        AND instr(reason, char(0)) = 0
    ),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    updated_at TEXT NOT NULL CHECK (
        typeof(updated_at) = 'text'
        AND updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    started_at TEXT CHECK (
        started_at IS NULL
        OR started_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    terminal_at TEXT CHECK (
        terminal_at IS NULL
        OR terminal_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    CHECK (updated_at >= created_at),
    CHECK (started_at IS NULL OR started_at >= created_at),
    CHECK (terminal_at IS NULL OR started_at IS NULL OR terminal_at >= started_at),
    CHECK (
        (state = 'queued'
            AND claimed_generation_id IS NULL
            AND agent_run_invocation_id IS NULL
            AND job_id IS NULL AND run_id IS NULL AND move_id IS NULL
            AND output_message_id IS NULL AND output_content_object_id IS NULL
            AND started_at IS NULL AND terminal_at IS NULL)
        OR
        (state IN ('running', 'cancellation_requested')
            AND claimed_generation_id IS NOT NULL
            AND output_message_id IS NULL AND output_content_object_id IS NULL
            AND started_at IS NOT NULL AND terminal_at IS NULL)
        OR
        (state = 'completed'
            AND claimed_generation_id IS NOT NULL
            AND agent_run_invocation_id IS NOT NULL
            AND job_id IS NOT NULL AND run_id IS NOT NULL AND move_id IS NOT NULL
            AND output_message_id IS NOT NULL AND output_content_object_id IS NOT NULL
            AND started_at IS NOT NULL AND terminal_at IS NOT NULL)
        OR
        (state IN ('failed', 'outcome_unknown')
            AND claimed_generation_id IS NOT NULL
            AND output_message_id IS NULL AND output_content_object_id IS NULL
            AND started_at IS NOT NULL AND terminal_at IS NOT NULL)
        OR
        (state = 'cancelled'
            AND output_message_id IS NULL AND output_content_object_id IS NULL
            AND terminal_at IS NOT NULL
            AND ((claimed_generation_id IS NULL AND started_at IS NULL)
                 OR (claimed_generation_id IS NOT NULL AND started_at IS NOT NULL)))
    )
);

INSERT INTO conversation_agent_turns SELECT * FROM conversation_agent_turns_v1;
DROP TABLE conversation_agent_turns_v1;

CREATE UNIQUE INDEX conversation_agent_turns_one_active_per_conversation
ON conversation_agent_turns (conversation_id)
WHERE state IN ('queued', 'running', 'cancellation_requested');

CREATE INDEX conversation_agent_turns_conversation_sequence_idx
ON conversation_agent_turns (conversation_id, accepted_event_sequence);

CREATE INDEX conversation_agent_turns_queue_idx
ON conversation_agent_turns (state, accepted_event_sequence);

CREATE TABLE conversation_agent_sessions (
    conversation_id TEXT PRIMARY KEY REFERENCES branes(id) CHECK (
        typeof(conversation_id) = 'text' AND length(conversation_id) = 36
    ),
    title_override TEXT CHECK (
        title_override IS NULL
        OR (
            typeof(title_override) = 'text'
            AND length(CAST(title_override AS BLOB)) BETWEEN 1 AND 160
            AND title_override = trim(title_override)
            AND instr(title_override, char(0)) = 0
        )
    ),
    archived INTEGER NOT NULL DEFAULT 0 CHECK (
        typeof(archived) = 'integer' AND archived IN (0, 1)
    ),
    revision INTEGER NOT NULL CHECK (
        typeof(revision) = 'integer' AND revision >= 1
    ),
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    latest_event_sequence INTEGER NOT NULL CHECK (
        typeof(latest_event_sequence) = 'integer' AND latest_event_sequence >= 1
    ),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    updated_at TEXT NOT NULL CHECK (
        typeof(updated_at) = 'text'
        AND updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    CHECK (updated_at >= created_at)
);

INSERT INTO conversation_agent_sessions (
    conversation_id,
    title_override,
    archived,
    revision,
    latest_event_id,
    latest_event_sequence,
    created_at,
    updated_at
)
SELECT
    b.id,
    NULL,
    0,
    1,
    b.source_event_id,
    e.sequence,
    b.created_at,
    b.created_at
FROM branes AS b
JOIN events AS e ON e.id = b.source_event_id
WHERE b.brane_type = 'core.conversation';

CREATE INDEX conversation_agent_sessions_visible_updated_idx
ON conversation_agent_sessions (archived, updated_at DESC, conversation_id);
