-- Fresh-install baseline: conversations schedules.
-- Definitions preserve the completed private pre-release schema.

CREATE TABLE captured_artifact_versions (
    artifact_version_id TEXT PRIMARY KEY NOT NULL,
    artifact_id TEXT NOT NULL,
    content_object_id TEXT NOT NULL,
    FOREIGN KEY (artifact_version_id) REFERENCES branes(id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_id) REFERENCES branes(id),
    FOREIGN KEY (content_object_id) REFERENCES captured_file_objects(object_id)
);

CREATE INDEX captured_artifact_versions_artifact_id_idx ON captured_artifact_versions(artifact_id);

CREATE INDEX captured_artifact_versions_content_object_id_idx ON captured_artifact_versions(content_object_id);

CREATE TABLE captured_file_objects (
    object_id TEXT PRIMARY KEY NOT NULL CHECK (length(object_id)=64 AND object_id NOT GLOB '*[^0-9a-f]*'),
    size_bytes BIGINT NOT NULL CHECK (size_bytes BETWEEN 0 AND 16777216)
);

CREATE TABLE captured_model_profile_revisions (
    revision TEXT PRIMARY KEY NOT NULL CHECK (length(revision)=36 AND substr(revision,1,4)='rev_' AND substr(revision,5) NOT GLOB '*[^0-9a-f]*'),
    preset_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL CHECK (length(CAST(display_name AS BLOB)) BETWEEN 1 AND 128),
    agent_provider_id TEXT NOT NULL CHECK (length(CAST(agent_provider_id AS BLOB)) BETWEEN 1 AND 255),
    agent_provider_plugin_id TEXT NOT NULL CHECK (length(CAST(agent_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255),
    model_provider_id TEXT NOT NULL CHECK (length(CAST(model_provider_id AS BLOB)) BETWEEN 1 AND 255),
    model_provider_plugin_id TEXT NOT NULL CHECK (length(CAST(model_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255),
    model_id TEXT NOT NULL CHECK (length(CAST(model_id AS BLOB)) BETWEEN 1 AND 255),
    FOREIGN KEY (preset_id) REFERENCES agent_run_model_only_composition_presets(preset_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX captured_model_profile_revisions_preset_id_idx ON captured_model_profile_revisions(preset_id);

CREATE TABLE captured_routing_profile_revisions (
    revision TEXT PRIMARY KEY NOT NULL CHECK (length(revision)=36 AND substr(revision,1,4)='rev_' AND substr(revision,5) NOT GLOB '*[^0-9a-f]*'),
    profile_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE,
    FOREIGN KEY (profile_id) REFERENCES routing_profiles(profile_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX captured_router_profile_idx ON captured_routing_profile_revisions(profile_id);

CREATE TABLE captured_sequential_profile_revisions (
    revision TEXT PRIMARY KEY NOT NULL CHECK (length(revision)=36 AND substr(revision,1,4)='rev_' AND substr(revision,5) NOT GLOB '*[^0-9a-f]*'),
    preset_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE,
    FOREIGN KEY (preset_id) REFERENCES agent_run_sequential_composition_presets(preset_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX captured_sequential_profile_preset_idx ON captured_sequential_profile_revisions(preset_id);

CREATE TABLE captured_tool_binding_references (
    binding_digest TEXT PRIMARY KEY NOT NULL CHECK (length(binding_digest)=71 AND substr(binding_digest,1,7)='sha256:' AND substr(binding_digest,8) NOT GLOB '*[^0-9a-f]*'),
    binding_id TEXT NOT NULL CHECK (length(binding_id)=36),
    source_event_id TEXT NOT NULL,
    binding_position INTEGER NOT NULL CHECK (binding_position BETWEEN 1 AND 32),
    UNIQUE (source_event_id,binding_position),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE TABLE conversation_agent_session_content_deletions (
    session_id TEXT NOT NULL CHECK (
        typeof(session_id) = 'text' AND length(session_id) = 36
    ),
    content_object_id TEXT NOT NULL CHECK (
        typeof(content_object_id) = 'text'
        AND length(content_object_id) = 64
        AND content_object_id NOT GLOB '*[^0123456789abcdef]*'
    ),
    deletion_event_id TEXT NOT NULL REFERENCES events(id) CHECK (
        typeof(deletion_event_id) = 'text' AND length(deletion_event_id) = 36
    ),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    PRIMARY KEY (session_id, content_object_id)
);

CREATE INDEX conversation_agent_session_content_deletions_created_idx
ON conversation_agent_session_content_deletions (created_at, session_id, content_object_id);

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

CREATE INDEX conversation_agent_sessions_visible_updated_idx
ON conversation_agent_sessions (archived, updated_at DESC, conversation_id);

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

CREATE INDEX conversation_agent_turn_attachments_version_idx
ON conversation_agent_turn_attachments (artifact_version_id, turn_id);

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
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4'
    )),
    state TEXT NOT NULL CHECK (
        state IN (
            'queued', 'running', 'cancellation_requested', 'cancelled',
            'completed', 'failed', 'outcome_unknown'
        )
    ),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision >= 1),
    command_origin TEXT NOT NULL CHECK (command_origin IN ('local.cli', 'local.http', 'remote.channel', 'managed.http')),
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
                'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
                'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
                'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4'
            )
        )
    ), history_transition_id TEXT REFERENCES events(id),
    CHECK (command_origin <> 'managed.http' OR (
        execution_profile IN ('agent.run.single_move.model_only.v1', 'agent.run.single_move.contextual.v1')
        AND web_presenter_session_id IS NULL
    )),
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

CREATE INDEX conversation_agent_turns_active_work_order_idx
    ON conversation_agent_turns(created_at, turn_id)
    WHERE state IN ('queued', 'running', 'cancellation_requested');

CREATE INDEX conversation_agent_turns_conversation_sequence_idx
ON conversation_agent_turns (conversation_id, accepted_event_sequence);

CREATE INDEX conversation_agent_turns_job_lookup_idx
    ON conversation_agent_turns(job_id) WHERE job_id IS NOT NULL;

CREATE UNIQUE INDEX conversation_agent_turns_one_active_per_conversation
    ON conversation_agent_turns(conversation_id, COALESCE(history_transition_id, 'initial'))
    WHERE state IN ('queued', 'running', 'cancellation_requested');

CREATE INDEX conversation_agent_turns_queue_idx
ON conversation_agent_turns (state, accepted_event_sequence);

CREATE INDEX conversation_turn_history_sequence
    ON conversation_agent_turns(history_transition_id, accepted_event_sequence);

CREATE INDEX conversation_turns_by_run
    ON conversation_agent_turns(run_id) WHERE run_id IS NOT NULL;

CREATE UNIQUE INDEX schedule_turn_parent_key ON conversation_agent_turns(turn_id, conversation_id);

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

CREATE TRIGGER conversation_agent_turns_authority_provider_required_insert
BEFORE INSERT ON conversation_agent_turns
WHEN
    NEW.conversation_authority_agent_provider_id IS NULL
    OR NEW.conversation_authority_agent_provider_plugin_id IS NULL
BEGIN
    SELECT RAISE(ABORT, 'conversation turn authority Agent provider is required');
END;

CREATE TRIGGER conversation_agent_turns_execution_profile_immutable
BEFORE UPDATE OF execution_profile ON conversation_agent_turns
WHEN NEW.execution_profile <> OLD.execution_profile
BEGIN
    SELECT RAISE(ABORT, 'conversation turn execution profile is immutable');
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
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4'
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
                'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
                'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
                'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4'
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

CREATE TRIGGER conversation_turn_history_insert BEFORE INSERT ON conversation_agent_turns
WHEN NOT EXISTS (
    SELECT 1 FROM events a WHERE a.id = NEW.accepted_event_id
      AND a.sequence = NEW.accepted_event_sequence
      AND a.event_type = 'kernel.conversation.turn.accepted'
      AND a.source = 'kernel.conversation.runtime'
      AND json_extract(a.payload_json, '$.turn_id') = NEW.turn_id
      AND json_extract(a.payload_json, '$.conversation_id') = NEW.conversation_id
) OR NEW.history_transition_id IS NOT (
    SELECT h.id FROM events h WHERE h.event_type = 'kernel.storage.history_transitioned.v1'
      AND h.sequence < NEW.accepted_event_sequence ORDER BY h.sequence DESC LIMIT 1
)
BEGIN
    SELECT RAISE(ABORT, 'Turn history must match canonical acceptance');
END;

CREATE TRIGGER conversation_turn_history_update BEFORE UPDATE ON conversation_agent_turns
WHEN NEW.history_transition_id IS NOT OLD.history_transition_id
  OR OLD.history_transition_id IS NOT (
    SELECT h.id FROM events h WHERE h.event_type = 'kernel.storage.history_transitioned.v1'
    ORDER BY h.sequence DESC LIMIT 1
  )
BEGIN
    SELECT RAISE(ABORT, 'Historical turns cannot gain current mutation authority');
END;

CREATE TABLE conversation_input_controls (
    session_id TEXT PRIMARY KEY REFERENCES branes(id),
    revision INTEGER NOT NULL,
    paused INTEGER NOT NULL CHECK (paused IN (0, 1)),
    reviewed_turn_id TEXT REFERENCES branes(id),
    latest_event_id TEXT NOT NULL REFERENCES events(id)
);

CREATE TABLE conversation_pending_inputs (
    input_id TEXT PRIMARY KEY REFERENCES branes(id),
    session_id TEXT NOT NULL REFERENCES branes(id),
    mode TEXT NOT NULL CHECK (mode IN ('queue', 'steer')),
    revision INTEGER NOT NULL CHECK (revision > 0),
    state TEXT NOT NULL CHECK (state IN
        ('pending', 'dispatching', 'running', 'applied', 'held', 'completed', 'removed')),
    position INTEGER NOT NULL,
    command_object_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    target_turn_id TEXT REFERENCES branes(id),
    turn_id TEXT REFERENCES branes(id),
    reason TEXT,
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    FOREIGN KEY(input_id,command_object_id)
        REFERENCES structured_content_references(brane_id,object_id)
);

CREATE INDEX pending_inputs_by_session ON conversation_pending_inputs(session_id, position);

CREATE INDEX pending_inputs_by_turn ON conversation_pending_inputs(target_turn_id, state);

CREATE TABLE conversation_routing_attempts (
    attempt_id TEXT PRIMARY KEY REFERENCES branes(id),
    conversation_id TEXT NOT NULL REFERENCES branes(id),
    request_key_digest TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL,
    turn_id TEXT UNIQUE REFERENCES branes(id),
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    payload_json TEXT NOT NULL
, history_transition_id TEXT REFERENCES events(id));

CREATE UNIQUE INDEX conversation_routing_active
    ON conversation_routing_attempts(conversation_id, COALESCE(history_transition_id, 'initial'))
    WHERE state IN ('reserved', 'classifying', 'selected', 'dispatching');

CREATE INDEX routing_attempts_by_conversation
ON conversation_routing_attempts(conversation_id);

CREATE TRIGGER conversation_routing_history_insert BEFORE INSERT ON conversation_routing_attempts
WHEN NOT EXISTS (
    SELECT 1 FROM branes b JOIN events a ON a.id = b.source_event_id
    WHERE b.id = NEW.attempt_id AND b.brane_type = 'core.conversation.routing_attempt.v1'
      AND a.id = NEW.latest_event_id
      AND a.event_type = 'kernel.profile_routing.attempt.updated'
      AND a.source = 'kernel.profile_routing'
      AND json_extract(a.payload_json, '$.attempt_id') = NEW.attempt_id
      AND json_extract(a.payload_json, '$.session_id') = NEW.conversation_id
      AND json_extract(a.payload_json, '$.revision') = 1 AND NEW.revision = 1
      AND json_extract(a.payload_json, '$.state') = 'reserved' AND NEW.state = 'reserved'
) OR NEW.history_transition_id IS NOT (
    SELECT h.id FROM events h WHERE h.event_type = 'kernel.storage.history_transitioned.v1'
      AND h.sequence < (SELECT a.sequence FROM events a WHERE a.id = NEW.latest_event_id)
    ORDER BY h.sequence DESC LIMIT 1
)
BEGIN
    SELECT RAISE(ABORT, 'Routing history must match canonical reservation');
END;

CREATE TRIGGER conversation_routing_history_update BEFORE UPDATE ON conversation_routing_attempts
WHEN NEW.history_transition_id IS NOT OLD.history_transition_id
  OR OLD.history_transition_id IS NOT (
    SELECT h.id FROM events h WHERE h.event_type = 'kernel.storage.history_transitioned.v1'
    ORDER BY h.sequence DESC LIMIT 1
  )
BEGIN
    SELECT RAISE(ABORT, 'Historical routing cannot gain current mutation authority');
END;

CREATE TABLE personal_command_attachments (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 8),
    artifact_version_id TEXT NOT NULL,
    display_name TEXT NOT NULL CHECK (length(CAST(display_name AS BLOB)) BETWEEN 1 AND 255),
    media_type TEXT NOT NULL CHECK (length(CAST(media_type AS BLOB)) BETWEEN 1 AND 127),
    PRIMARY KEY (object_id,position),
    UNIQUE (object_id,artifact_version_id),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_version_id) REFERENCES captured_artifact_versions(artifact_version_id)
);

CREATE INDEX personal_command_artifact_idx ON personal_command_attachments(artifact_version_id);

CREATE TABLE personal_command_kinds (
    object_id TEXT PRIMARY KEY NOT NULL,
    command_kind TEXT NOT NULL CHECK (command_kind IN ('ordinary_text','ordinary','function_tools','routing')),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE
);

CREATE TABLE personal_command_response_operators (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    provider_id TEXT NOT NULL CHECK (length(CAST(provider_id AS BLOB)) BETWEEN 1 AND 255),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_command_run_defaults(object_id) ON DELETE CASCADE
);

CREATE TABLE personal_command_run_defaults (
    object_id TEXT PRIMARY KEY NOT NULL,
    computer_allowance BIGINT NOT NULL CHECK (computer_allowance BETWEEN 1 AND 9007199254740991 AND typeof(computer_allowance)='integer'),
    delegation_lifetime_seconds BIGINT NOT NULL CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991 AND typeof(delegation_lifetime_seconds)='integer'),
    response_operators_present INTEGER NOT NULL CHECK (response_operators_present IN (0,1)),
    FOREIGN KEY (object_id) REFERENCES personal_ordinary_commands(object_id) ON DELETE CASCADE
);

CREATE TABLE personal_command_text_blocks (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    block_text TEXT NOT NULL,
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK (length(CAST(block_text AS BLOB)) BETWEEN 1 AND 16384)
);

CREATE TABLE personal_execution_controls (
    object_id TEXT NOT NULL,
    computer_allowance BIGINT NOT NULL CHECK (computer_allowance BETWEEN 1 AND 9007199254740991 AND typeof(computer_allowance)='integer'),
    delegation_lifetime_seconds BIGINT NOT NULL CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991 AND typeof(delegation_lifetime_seconds)='integer'),
    attachments_present INTEGER NOT NULL CHECK (attachments_present IN (0,1)),
    attachment_egress_confirmed_present INTEGER NOT NULL CHECK (attachment_egress_confirmed_present IN (0,1)),
    read_requests_present INTEGER NOT NULL CHECK (read_requests_present IN (0,1)),
    response_construction_present INTEGER NOT NULL CHECK (response_construction_present IN (0,1)),
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    attachment_egress_confirmed INTEGER NOT NULL CHECK (attachment_egress_confirmed IN (0,1)),
    response_selection_present INTEGER NOT NULL CHECK (response_selection_present IN (0,1)),
    authority_scope TEXT CHECK (length(CAST(authority_scope AS BLOB)) BETWEEN 1 AND 512),
    shell_origin TEXT CHECK (length(CAST(shell_origin AS BLOB)) BETWEEN 1 AND 2048),
    presenter_session_id TEXT CHECK (length(CAST(presenter_session_id AS BLOB))=36),
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK (attachment_egress_confirmed=0 OR (attachments_present=1 AND attachment_egress_confirmed_present=1)),
    CHECK (response_selection_present=0 OR response_construction_present=1),
    CHECK (surface_present=1 OR (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL))
);

CREATE TABLE personal_execution_read_arguments (
    object_id TEXT NOT NULL,
    request_position INTEGER NOT NULL CHECK (request_position BETWEEN 1 AND 32),
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    arguments_json TEXT NOT NULL CHECK (json_valid(arguments_json) AND json_type(arguments_json)='object' AND length(CAST(arguments_json AS BLOB)) BETWEEN 2 AND 131072),
    PRIMARY KEY (object_id,request_position,position),
    FOREIGN KEY (object_id,request_position) REFERENCES personal_execution_read_requests(object_id,position) ON DELETE CASCADE
);

CREATE TABLE personal_execution_read_bindings (
    object_id TEXT NOT NULL,
    request_position INTEGER NOT NULL CHECK (request_position BETWEEN 1 AND 32),
    binding_digest TEXT NOT NULL,
    PRIMARY KEY (object_id,request_position,binding_digest),
    FOREIGN KEY (object_id,request_position) REFERENCES personal_execution_read_requests(object_id,position) ON DELETE CASCADE,
    FOREIGN KEY (binding_digest) REFERENCES captured_tool_binding_references(binding_digest)
);

CREATE INDEX personal_tool_read_binding_idx ON personal_execution_read_bindings(binding_digest);

CREATE TABLE personal_execution_read_requests (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    maximum_call_count INTEGER NOT NULL CHECK (maximum_call_count BETWEEN 1 AND 32),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE
);

CREATE TABLE personal_execution_response_operators (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    provider_id TEXT NOT NULL CHECK (length(CAST(provider_id AS BLOB)) BETWEEN 1 AND 255),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE
);

CREATE TABLE personal_ordinary_commands (
    object_id TEXT PRIMARY KEY NOT NULL,
    profile_revision TEXT NOT NULL,
    model_id TEXT CHECK (length(CAST(model_id AS BLOB)) BETWEEN 1 AND 1020 AND length(model_id) BETWEEN 1 AND 255),
    model_id_present INTEGER NOT NULL CHECK (model_id_present IN (0,1)),
    attachments_present INTEGER NOT NULL CHECK (attachments_present IN (0,1)),
    attachment_egress_confirmed_present INTEGER NOT NULL CHECK (attachment_egress_confirmed_present IN (0,1)),
    sequential_preset_id_present INTEGER NOT NULL CHECK (sequential_preset_id_present IN (0,1)),
    sequential_preset_revision_present INTEGER NOT NULL CHECK (sequential_preset_revision_present IN (0,1)),
    run_defaults_present INTEGER NOT NULL CHECK (run_defaults_present IN (0,1)),
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    authority_scope TEXT CHECK (length(CAST(authority_scope AS BLOB)) BETWEEN 1 AND 512),
    shell_origin TEXT CHECK (length(CAST(shell_origin AS BLOB)) BETWEEN 1 AND 2048),
    presenter_session_id TEXT CHECK (length(CAST(presenter_session_id AS BLOB))=36),
    sequential_revision TEXT,
    attachment_egress_confirmed INTEGER NOT NULL CHECK (attachment_egress_confirmed IN (0,1)),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_model_profile_revisions(revision),
    FOREIGN KEY (sequential_revision) REFERENCES captured_sequential_profile_revisions(revision),
    CHECK (sequential_revision IS NULL OR (sequential_preset_id_present=1 AND sequential_preset_revision_present=1)),
    CHECK (attachment_egress_confirmed=0 OR (attachments_present=1 AND attachment_egress_confirmed_present=1)),
    CHECK (model_id IS NULL OR model_id_present=1),
    CHECK (surface_present=1 OR (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL))
);

CREATE INDEX personal_command_sequential_idx ON personal_ordinary_commands(sequential_revision);

CREATE INDEX personal_ordinary_commands_profile_idx ON personal_ordinary_commands(profile_revision);

CREATE TABLE personal_router_commands (
    object_id TEXT NOT NULL,
    profile_revision TEXT NOT NULL,
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_routing_profile_revisions(revision)
);

CREATE INDEX personal_router_profile_idx ON personal_router_commands(profile_revision);

CREATE TABLE personal_steering_commands (
    object_id TEXT PRIMARY KEY NOT NULL,
    command_text TEXT NOT NULL,
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    authority_scope TEXT CHECK (length(CAST(authority_scope AS BLOB)) BETWEEN 1 AND 512),
    shell_origin TEXT CHECK (length(CAST(shell_origin AS BLOB)) BETWEEN 1 AND 2048),
    presenter_session_id TEXT CHECK (length(CAST(presenter_session_id AS BLOB))=36),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE,
    CHECK (
        (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL)
        OR (surface_present=1 AND authority_scope IS NOT NULL AND shell_origin IS NOT NULL
            AND presenter_session_id IS NOT NULL)
    ),
    CHECK (length(CAST(command_text AS BLOB)) BETWEEN 1 AND 16384)
);

CREATE TABLE personal_tool_commands (
    object_id TEXT NOT NULL,
    profile_revision TEXT NOT NULL,
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_sequential_profile_revisions(revision)
);

CREATE INDEX personal_tool_profile_idx ON personal_tool_commands(profile_revision);

CREATE TABLE prior_attempt_authorities (
    authority_id TEXT PRIMARY KEY REFERENCES branes(id),
    node_relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id),
    node_id TEXT NOT NULL REFERENCES enrolled_nodes(node_id),
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    context_id TEXT COLLATE BINARY NOT NULL,
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    operation_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    origin_generation TEXT NOT NULL,
    evidence_contract TEXT COLLATE BINARY NOT NULL,
    credential_id TEXT NOT NULL UNIQUE,
    verifier_digest TEXT NOT NULL CHECK (length(verifier_digest) = 64),
    intake_state TEXT NOT NULL CHECK (intake_state IN ('active', 'revoked')),
    custody_state TEXT NOT NULL CHECK (custody_state IN ('unresolved', 'settled', 'disposed')),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    retained_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    UNIQUE (store_id, history_id, node_id, operation_id, attempt_id)
);

CREATE TABLE private_conversation_deletions (
    conversation_id TEXT PRIMARY KEY,
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    conversation_event_id TEXT NOT NULL REFERENCES events(id),
    ownership_relation_id TEXT NOT NULL,
    ownership_event_id TEXT NOT NULL REFERENCES events(id),
    deletion_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    previous_revision INTEGER NOT NULL CHECK (previous_revision > 0),
    command_origin TEXT NOT NULL CHECK (command_origin IN ('local.cli', 'local.http', 'managed.http')),
    UNIQUE(conversation_id, deletion_event_id)
);

CREATE INDEX private_conversation_deletions_scope
ON private_conversation_deletions(principal_id, private_space_id, conversation_id);

CREATE TABLE scheduled_conversation_refs (
    conversation_id TEXT PRIMARY KEY,
    creation_event_id TEXT NOT NULL,
    live_conversation_id TEXT,
    deletion_event_id TEXT,
    FOREIGN KEY(creation_event_id) REFERENCES events(id),
    FOREIGN KEY(live_conversation_id) REFERENCES conversation_agent_sessions(conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_conversation_id IS NOT NULL AND live_conversation_id = conversation_id AND deletion_event_id IS NULL)
        OR (live_conversation_id IS NULL AND deletion_event_id IS NOT NULL))
);

CREATE TABLE scheduled_definition_metadata (
    object_id TEXT PRIMARY KEY NOT NULL,
    title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 160 AND length(trim(title))>0),
    provider_id TEXT NOT NULL CHECK (length(provider_id) BETWEEN 1 AND 255 AND length(trim(provider_id))>0),
    conversation_mode TEXT NOT NULL CHECK (conversation_mode IN ('new','reuse')),
    frequency TEXT NOT NULL CHECK (frequency IN ('once','hourly','daily','weekly','monthly')),
    timezone TEXT NOT NULL CHECK (length(timezone) BETWEEN 1 AND 100 AND length(trim(timezone))>0),
    hour INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23 AND typeof(hour)='integer'),
    minute INTEGER NOT NULL CHECK (minute BETWEEN 0 AND 59 AND typeof(minute)='integer'),
    weekday INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6 AND typeof(weekday)='integer'),
    monthday INTEGER NOT NULL CHECK (monthday BETWEEN 1 AND 31 AND typeof(monthday)='integer'),
    once_at TEXT,
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK ((frequency='once' AND once_at IS NOT NULL AND length(once_at)=20 AND once_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')
        OR (frequency<>'once' AND once_at IS NULL))
);

CREATE TABLE scheduled_occurrences (
    occurrence_id TEXT PRIMARY KEY REFERENCES branes(id),
    definition_id TEXT NOT NULL REFERENCES scheduled_task_definitions(definition_id),
    revision INTEGER NOT NULL CHECK(revision > 0),
    due_at TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('claimed','running','completed','failed','cancelled','outcome_unknown','skipped')),
    session_id TEXT REFERENCES scheduled_conversation_refs(conversation_id),
    turn_id TEXT,
    reason TEXT,
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    FOREIGN KEY(turn_id, session_id) REFERENCES scheduled_turn_refs(turn_id, conversation_id),
    UNIQUE(definition_id, due_at),
    CHECK(turn_id IS NULL OR session_id IS NOT NULL)
);

CREATE INDEX scheduled_occurrence_state ON scheduled_occurrences(state);

CREATE TABLE scheduled_task_definitions (
    definition_id TEXT PRIMARY KEY REFERENCES events(id),
    schedule_id TEXT NOT NULL,
    content_object_id TEXT NOT NULL REFERENCES scheduled_definition_metadata(object_id),
    UNIQUE(schedule_id, definition_id),
    FOREIGN KEY(schedule_id, content_object_id)
        REFERENCES structured_content_references(brane_id, object_id)
);

CREATE INDEX scheduled_definition_parent ON scheduled_task_definitions(schedule_id);

CREATE TABLE scheduled_tasks (
    schedule_id TEXT PRIMARY KEY REFERENCES branes(id),
    revision INTEGER NOT NULL CHECK(revision > 0),
    definition_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('active','paused','completed','missed','deleted')),
    next_at TEXT,
    conversation_id TEXT REFERENCES scheduled_conversation_refs(conversation_id),
    reason TEXT,
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    FOREIGN KEY(schedule_id, definition_id)
        REFERENCES scheduled_task_definitions(schedule_id, definition_id),
    CHECK(state != 'active' OR next_at IS NOT NULL)
);

CREATE INDEX scheduled_tasks_due ON scheduled_tasks(state, next_at);

CREATE TABLE scheduled_turn_refs (
    turn_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    accepted_event_id TEXT NOT NULL,
    live_turn_id TEXT,
    deletion_event_id TEXT,
    UNIQUE(turn_id, conversation_id),
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id),
    FOREIGN KEY(accepted_event_id) REFERENCES events(id),
    FOREIGN KEY(live_turn_id, conversation_id) REFERENCES conversation_agent_turns(turn_id, conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_turn_id IS NOT NULL AND live_turn_id = turn_id AND deletion_event_id IS NULL)
        OR (live_turn_id IS NULL AND deletion_event_id IS NOT NULL))
);

