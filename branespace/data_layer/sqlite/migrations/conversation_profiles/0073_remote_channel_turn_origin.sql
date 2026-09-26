-- ADR-170: admit distinct remote-channel attribution to durable conversation turns.
-- Preserve all existing rows, attachments, authority and presenter bindings,
-- indexes and immutability triggers. Existing execution identities do not change.

ALTER TABLE conversation_agent_turn_attachments
RENAME TO conversation_agent_turn_attachments_v73;

ALTER TABLE conversation_agent_turns RENAME TO conversation_agent_turns_v73;

DROP TRIGGER conversation_agent_turns_execution_profile_immutable;
DROP TRIGGER conversation_agent_turns_authority_provider_required_insert;
DROP TRIGGER conversation_agent_turns_authority_provider_immutable;
DROP TRIGGER conversation_agent_turns_web_presenter_cross_product_insert;
DROP TRIGGER conversation_agent_turns_web_presenter_immutable;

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
    execution_profile TEXT NOT NULL CHECK (execution_profile IN (
        'agent.run.single_move.model_only.v1',
        'agent.run.single_move.contextual.v1',
        'agent.run.single_move.conversation_history.model_only.v1',
        'agent.run.single_move.conversation_history.contextual.v1',
        'agent.run.single_move.conversation_artifacts.model_only.v1',
        'agent.run.single_move.conversation_artifacts.contextual.v1',
        'agent.run.sequential.trusted_host.v1',
        'agent.run.sequential.contextual_trusted_host.v1',
        'agent.run.sequential.conversation_trusted_host.v1',
        'agent.run.sequential.conversation_contextual_trusted_host.v1',
        'agent.run.sequential.conversation_tools_trusted_host.v2',
        'agent.run.sequential.conversation_contextual_tools_trusted_host.v2',
        'agent.run.sequential.conversation_tools_trusted_host.v3',
        'agent.run.sequential.conversation_contextual_tools_trusted_host.v3',
        'agent.run.sequential.conversation_tools_trusted_host.v4',
        'agent.run.sequential.conversation_contextual_tools_trusted_host.v4',
        'agent.run.sequential.conversation_contextual_tools_trusted_host.v5',
        'agent.run.sequential.conversation_function_tools_trusted_host.v1',
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2'
    )),
    state TEXT NOT NULL CHECK (
        state IN (
            'queued', 'running', 'cancellation_requested', 'cancelled',
            'completed', 'failed', 'outcome_unknown'
        )
    ),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision >= 1),
    command_origin TEXT NOT NULL CHECK (command_origin IN ('local.cli', 'local.http', 'remote.channel')),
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
    conversation_authority_agent_provider_id TEXT CHECK (
        conversation_authority_agent_provider_id IS NULL
        OR (
            typeof(conversation_authority_agent_provider_id) = 'text'
            AND length(CAST(conversation_authority_agent_provider_id AS BLOB)) BETWEEN 1 AND 255
            AND conversation_authority_agent_provider_id = trim(
                conversation_authority_agent_provider_id
            )
            AND instr(conversation_authority_agent_provider_id, char(0)) = 0
        )
    ),
    conversation_authority_agent_provider_plugin_id TEXT CHECK (
        conversation_authority_agent_provider_plugin_id IS NULL
        OR (
            typeof(conversation_authority_agent_provider_plugin_id) = 'text'
            AND length(
                CAST(conversation_authority_agent_provider_plugin_id AS BLOB)
            ) BETWEEN 1 AND 255
            AND conversation_authority_agent_provider_plugin_id = trim(
                conversation_authority_agent_provider_plugin_id
            )
            AND instr(conversation_authority_agent_provider_plugin_id, char(0)) = 0
        )
    ),
    web_presenter_session_id TEXT CHECK (
        web_presenter_session_id IS NULL
        OR (
            typeof(web_presenter_session_id) = 'text'
            AND length(web_presenter_session_id) = 36
            AND substr(web_presenter_session_id, 9, 1) = '-'
            AND substr(web_presenter_session_id, 14, 1) = '-'
            AND substr(web_presenter_session_id, 19, 1) = '-'
            AND substr(web_presenter_session_id, 24, 1) = '-'
            AND length(replace(web_presenter_session_id, '-', '')) = 32
            AND web_presenter_session_id NOT GLOB '*[^0123456789abcdef-]*'
            AND command_origin = 'local.http'
            AND execution_profile IN (
                'agent.run.sequential.trusted_host.v1',
                'agent.run.sequential.contextual_trusted_host.v1',
                'agent.run.sequential.conversation_trusted_host.v1',
                'agent.run.sequential.conversation_contextual_trusted_host.v1',
                'agent.run.sequential.conversation_tools_trusted_host.v2',
                'agent.run.sequential.conversation_contextual_tools_trusted_host.v2',
                'agent.run.sequential.conversation_tools_trusted_host.v3',
                'agent.run.sequential.conversation_contextual_tools_trusted_host.v3',
                'agent.run.sequential.conversation_tools_trusted_host.v4',
                'agent.run.sequential.conversation_contextual_tools_trusted_host.v4',
                'agent.run.sequential.conversation_contextual_tools_trusted_host.v5',
                'agent.run.sequential.conversation_function_tools_trusted_host.v1',
                'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
                'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2'
            )
        )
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

INSERT INTO conversation_agent_turns (
    turn_id, conversation_id, submitted_message_id, submitted_content_object_id,
    preset_id, preset_revision, preset_display_name, agent_provider_id,
    agent_provider_plugin_id, model_provider_id, model_provider_plugin_id, model_id,
    execution_profile, state, revision, command_origin, claimed_generation_id,
    agent_run_invocation_id, job_id, run_id, move_id, output_message_id,
    output_content_object_id, accepted_event_id, accepted_event_sequence,
    latest_event_id, latest_event_sequence, reason_code, reason, created_at,
    updated_at, started_at, terminal_at, conversation_authority_agent_provider_id,
    conversation_authority_agent_provider_plugin_id, web_presenter_session_id
)
SELECT
    turn_id, conversation_id, submitted_message_id, submitted_content_object_id,
    preset_id, preset_revision, preset_display_name, agent_provider_id,
    agent_provider_plugin_id, model_provider_id, model_provider_plugin_id, model_id,
    execution_profile, state, revision, command_origin, claimed_generation_id,
    agent_run_invocation_id, job_id, run_id, move_id, output_message_id,
    output_content_object_id, accepted_event_id, accepted_event_sequence,
    latest_event_id, latest_event_sequence, reason_code, reason, created_at,
    updated_at, started_at, terminal_at, conversation_authority_agent_provider_id,
    conversation_authority_agent_provider_plugin_id, web_presenter_session_id
FROM conversation_agent_turns_v73;

CREATE TABLE conversation_agent_turn_attachments (
    turn_id TEXT NOT NULL REFERENCES conversation_agent_turns(turn_id) ON DELETE CASCADE CHECK (
        typeof(turn_id) = 'text' AND length(turn_id) = 36
    ),
    position INTEGER NOT NULL CHECK (
        typeof(position) = 'integer' AND position BETWEEN 1 AND 8
    ),
    relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id) CHECK (
        typeof(relation_id) = 'text' AND length(relation_id) = 36
    ),
    artifact_id TEXT NOT NULL REFERENCES branes(id) CHECK (
        typeof(artifact_id) = 'text' AND length(artifact_id) = 36
    ),
    artifact_version_id TEXT NOT NULL REFERENCES branes(id) CHECK (
        typeof(artifact_version_id) = 'text' AND length(artifact_version_id) = 36
    ),
    content_object_id TEXT NOT NULL CHECK (
        typeof(content_object_id) = 'text'
        AND length(content_object_id) = 64
        AND content_object_id NOT GLOB '*[^0123456789abcdef]*'
    ),
    display_name TEXT NOT NULL CHECK (
        typeof(display_name) = 'text'
        AND length(CAST(display_name AS BLOB)) BETWEEN 1 AND 255
        AND display_name = trim(display_name)
        AND instr(display_name, char(0)) = 0
    ),
    media_type TEXT NOT NULL CHECK (
        typeof(media_type) = 'text'
        AND length(CAST(media_type AS BLOB)) BETWEEN 1 AND 127
        AND media_type = trim(media_type)
        AND instr(media_type, char(0)) = 0
    ),
    size_bytes INTEGER NOT NULL CHECK (
        typeof(size_bytes) = 'integer' AND size_bytes BETWEEN 0 AND 16777216
    ),
    egress_confirmed INTEGER NOT NULL CHECK (
        typeof(egress_confirmed) = 'integer' AND egress_confirmed = 1
    ),
    PRIMARY KEY (turn_id, position),
    UNIQUE (turn_id, artifact_version_id)
);

INSERT INTO conversation_agent_turn_attachments
SELECT * FROM conversation_agent_turn_attachments_v73;

DROP TABLE conversation_agent_turn_attachments_v73;
DROP TABLE conversation_agent_turns_v73;

CREATE UNIQUE INDEX conversation_agent_turns_one_active_per_conversation
ON conversation_agent_turns (conversation_id)
WHERE state IN ('queued', 'running', 'cancellation_requested');

CREATE INDEX conversation_agent_turns_conversation_sequence_idx
ON conversation_agent_turns (conversation_id, accepted_event_sequence);

CREATE INDEX conversation_agent_turns_queue_idx
ON conversation_agent_turns (state, accepted_event_sequence);

CREATE INDEX conversation_agent_turn_attachments_version_idx
ON conversation_agent_turn_attachments (artifact_version_id, turn_id);

CREATE TRIGGER conversation_agent_turns_execution_profile_immutable
BEFORE UPDATE OF execution_profile ON conversation_agent_turns
WHEN NEW.execution_profile <> OLD.execution_profile
BEGIN
    SELECT RAISE(ABORT, 'conversation turn execution profile is immutable');
END;

CREATE TRIGGER conversation_agent_turns_authority_provider_required_insert
BEFORE INSERT ON conversation_agent_turns
WHEN
    NEW.conversation_authority_agent_provider_id IS NULL
    OR NEW.conversation_authority_agent_provider_plugin_id IS NULL
BEGIN
    SELECT RAISE(ABORT, 'conversation turn authority Agent provider is required');
END;

CREATE TRIGGER conversation_agent_turns_authority_provider_immutable
BEFORE UPDATE OF
    conversation_authority_agent_provider_id,
    conversation_authority_agent_provider_plugin_id
ON conversation_agent_turns
WHEN
    NEW.conversation_authority_agent_provider_id IS NOT OLD.conversation_authority_agent_provider_id
    OR NEW.conversation_authority_agent_provider_plugin_id IS NOT OLD.conversation_authority_agent_provider_plugin_id
BEGIN
    SELECT RAISE(ABORT, 'conversation turn authority Agent provider is immutable');
END;

CREATE TRIGGER conversation_agent_turns_web_presenter_cross_product_insert
BEFORE INSERT ON conversation_agent_turns
WHEN
    (
        NEW.web_presenter_session_id IS NULL
        AND NEW.command_origin = 'local.http'
        AND NEW.execution_profile IN (
            'agent.run.sequential.trusted_host.v1',
            'agent.run.sequential.contextual_trusted_host.v1',
            'agent.run.sequential.conversation_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_trusted_host.v1',
            'agent.run.sequential.conversation_tools_trusted_host.v2',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v2',
            'agent.run.sequential.conversation_tools_trusted_host.v3',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v3',
            'agent.run.sequential.conversation_tools_trusted_host.v4',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v4',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v5',
            'agent.run.sequential.conversation_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2'
        )
    )
    OR (
        NEW.web_presenter_session_id IS NOT NULL
        AND (
            NEW.command_origin <> 'local.http'
            OR NEW.execution_profile NOT IN (
                'agent.run.sequential.trusted_host.v1',
                'agent.run.sequential.contextual_trusted_host.v1',
                'agent.run.sequential.conversation_trusted_host.v1',
                'agent.run.sequential.conversation_contextual_trusted_host.v1',
                'agent.run.sequential.conversation_tools_trusted_host.v2',
                'agent.run.sequential.conversation_contextual_tools_trusted_host.v2',
                'agent.run.sequential.conversation_tools_trusted_host.v3',
                'agent.run.sequential.conversation_contextual_tools_trusted_host.v3',
                'agent.run.sequential.conversation_tools_trusted_host.v4',
                'agent.run.sequential.conversation_contextual_tools_trusted_host.v4',
                'agent.run.sequential.conversation_contextual_tools_trusted_host.v5',
                'agent.run.sequential.conversation_function_tools_trusted_host.v1',
                'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
                'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2'
            )
        )
    )
BEGIN
    SELECT RAISE(
        ABORT,
        'conversation turn Web presenter binding does not match its origin and execution profile'
    );
END;

CREATE TRIGGER conversation_agent_turns_web_presenter_immutable
BEFORE UPDATE OF web_presenter_session_id ON conversation_agent_turns
WHEN NEW.web_presenter_session_id IS NOT OLD.web_presenter_session_id
BEGIN
    SELECT RAISE(ABORT, 'conversation turn Web presenter binding is immutable');
END;

-- Preserve the post-v60 lookup indexes when rebuilding the turn projection.
CREATE INDEX conversation_agent_turns_job_lookup_idx
    ON conversation_agent_turns(job_id) WHERE job_id IS NOT NULL;
CREATE INDEX conversation_agent_turns_active_work_order_idx
    ON conversation_agent_turns(created_at, turn_id)
    WHERE state IN ('queued', 'running', 'cancellation_requested');
