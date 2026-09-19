-- Expand the sequential preset registry to the additive v4 family and admit the
-- contextual artifact-custody v5 profile. Existing rows remain uninterpreted.

CREATE TABLE migration_0038_sequential_composition_preset_default AS
SELECT singleton, preset_id, preset_revision, set_at
FROM agent_run_sequential_composition_preset_default;

DROP TABLE agent_run_sequential_composition_preset_default;

CREATE TABLE agent_run_sequential_composition_presets_v0038 (
    preset_id TEXT PRIMARY KEY CHECK (
        typeof(preset_id) = 'text'
        AND length(preset_id) = 39
        AND substr(preset_id, 1, 7) = 'preset_'
        AND substr(preset_id, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    family TEXT NOT NULL CHECK (family IN (
        'agent.run.composition_preset.sequential_trusted_host.v1',
        'agent.run.composition_preset.sequential_trusted_host.v2',
        'agent.run.composition_preset.sequential_trusted_host.v3',
        'agent.run.composition_preset.sequential_trusted_host.v4'
    )),
    display_name TEXT NOT NULL CHECK (
        typeof(display_name) = 'text'
        AND length(CAST(display_name AS BLOB)) BETWEEN 1 AND 128
        AND display_name = trim(display_name)
        AND instr(display_name, char(0)) = 0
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
    memory_mode TEXT NOT NULL CHECK (memory_mode IN ('disabled', 'bound')),
    memory_plugin_id TEXT CHECK (
        memory_plugin_id IS NULL
        OR (
            typeof(memory_plugin_id) = 'text'
            AND length(CAST(memory_plugin_id AS BLOB)) BETWEEN 1 AND 255
            AND memory_plugin_id = trim(memory_plugin_id)
            AND instr(memory_plugin_id, char(0)) = 0
        )
    ),
    memory_recall_provider_id TEXT CHECK (
        memory_recall_provider_id IS NULL
        OR (
            typeof(memory_recall_provider_id) = 'text'
            AND length(CAST(memory_recall_provider_id AS BLOB)) BETWEEN 1 AND 255
            AND memory_recall_provider_id = trim(memory_recall_provider_id)
            AND instr(memory_recall_provider_id, char(0)) = 0
        )
    ),
    memory_observe_provider_id TEXT CHECK (
        memory_observe_provider_id IS NULL
        OR (
            typeof(memory_observe_provider_id) = 'text'
            AND length(CAST(memory_observe_provider_id AS BLOB)) BETWEEN 1 AND 255
            AND memory_observe_provider_id = trim(memory_observe_provider_id)
            AND instr(memory_observe_provider_id, char(0)) = 0
        )
    ),
    memory_scope_id TEXT CHECK (
        memory_scope_id IS NULL
        OR (
            typeof(memory_scope_id) = 'text'
            AND length(CAST(memory_scope_id AS BLOB)) BETWEEN 1 AND 255
            AND memory_scope_id = trim(memory_scope_id)
            AND instr(memory_scope_id, char(0)) = 0
        )
    ),
    computer_resource_reference TEXT NOT NULL CHECK (
        typeof(computer_resource_reference) = 'text'
        AND length(computer_resource_reference) = 36
        AND substr(computer_resource_reference, 9, 1) = '-'
        AND substr(computer_resource_reference, 14, 1) = '-'
        AND substr(computer_resource_reference, 19, 1) = '-'
        AND substr(computer_resource_reference, 24, 1) = '-'
        AND replace(computer_resource_reference, '-', '') NOT GLOB '*[^0123456789abcdef]*'
    ),
    image_generation_provider_id TEXT CHECK (
        image_generation_provider_id IS NULL
        OR (
            typeof(image_generation_provider_id) = 'text'
            AND length(CAST(image_generation_provider_id AS BLOB)) BETWEEN 1 AND 255
            AND image_generation_provider_id = trim(image_generation_provider_id)
            AND instr(image_generation_provider_id, char(0)) = 0
        )
    ),
    image_generation_provider_plugin_id TEXT CHECK (
        image_generation_provider_plugin_id IS NULL
        OR (
            typeof(image_generation_provider_plugin_id) = 'text'
            AND length(CAST(image_generation_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
            AND image_generation_provider_plugin_id = trim(image_generation_provider_plugin_id)
            AND instr(image_generation_provider_plugin_id, char(0)) = 0
        )
    ),
    image_generation_model_id TEXT CHECK (
        image_generation_model_id IS NULL
        OR (
            typeof(image_generation_model_id) = 'text'
            AND length(CAST(image_generation_model_id AS BLOB)) BETWEEN 1 AND 255
            AND image_generation_model_id = trim(image_generation_model_id)
            AND instr(image_generation_model_id, char(0)) = 0
        )
    ),
    web_search_provider_id TEXT CHECK (
        web_search_provider_id IS NULL
        OR (
            typeof(web_search_provider_id) = 'text'
            AND length(CAST(web_search_provider_id AS BLOB)) BETWEEN 1 AND 255
            AND web_search_provider_id = trim(web_search_provider_id)
            AND instr(web_search_provider_id, char(0)) = 0
        )
    ),
    web_search_provider_plugin_id TEXT CHECK (
        web_search_provider_plugin_id IS NULL
        OR (
            typeof(web_search_provider_plugin_id) = 'text'
            AND length(CAST(web_search_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
            AND web_search_provider_plugin_id = trim(web_search_provider_plugin_id)
            AND instr(web_search_provider_plugin_id, char(0)) = 0
        )
    ),
    web_search_model_id TEXT CHECK (
        web_search_model_id IS NULL
        OR (
            typeof(web_search_model_id) = 'text'
            AND length(CAST(web_search_model_id AS BLOB)) BETWEEN 1 AND 255
            AND web_search_model_id = trim(web_search_model_id)
            AND instr(web_search_model_id, char(0)) = 0
        )
    ),
    revision TEXT NOT NULL UNIQUE CHECK (
        typeof(revision) = 'text'
        AND length(revision) = 36
        AND substr(revision, 1, 4) = 'rev_'
        AND substr(revision, 5) NOT GLOB '*[^0123456789abcdef]*'
    ),
    status TEXT NOT NULL CHECK (status IN ('active', 'deleted')),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    updated_at TEXT NOT NULL CHECK (
        typeof(updated_at) = 'text'
        AND updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    deleted_at TEXT CHECK (
        deleted_at IS NULL
        OR (
            typeof(deleted_at) = 'text'
            AND deleted_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
        )
    ),
    CHECK (
        (memory_mode = 'disabled'
            AND memory_plugin_id IS NULL
            AND memory_recall_provider_id IS NULL
            AND memory_observe_provider_id IS NULL
            AND memory_scope_id IS NULL)
        OR
        (memory_mode = 'bound'
            AND memory_plugin_id IS NOT NULL
            AND memory_recall_provider_id IS NOT NULL
            AND memory_observe_provider_id IS NOT NULL
            AND memory_scope_id IS NOT NULL)
    ),
    CHECK (
        (family = 'agent.run.composition_preset.sequential_trusted_host.v1'
            AND image_generation_provider_id IS NULL
            AND image_generation_provider_plugin_id IS NULL
            AND image_generation_model_id IS NULL
            AND web_search_provider_id IS NULL
            AND web_search_provider_plugin_id IS NULL
            AND web_search_model_id IS NULL)
        OR
        (family IN (
                'agent.run.composition_preset.sequential_trusted_host.v2',
                'agent.run.composition_preset.sequential_trusted_host.v3',
                'agent.run.composition_preset.sequential_trusted_host.v4'
            )
            AND (
                (image_generation_provider_id IS NULL
                    AND image_generation_provider_plugin_id IS NULL
                    AND image_generation_model_id IS NULL)
                OR
                (image_generation_provider_id IS NOT NULL
                    AND image_generation_provider_plugin_id IS NOT NULL
                    AND image_generation_model_id IS NOT NULL)
            )
            AND (
                (web_search_provider_id IS NULL
                    AND web_search_provider_plugin_id IS NULL
                    AND web_search_model_id IS NULL)
                OR
                (web_search_provider_id IS NOT NULL
                    AND web_search_provider_plugin_id IS NOT NULL
                    AND web_search_model_id IS NOT NULL)
            ))
    ),
    CHECK (updated_at >= created_at),
    CHECK (
        (status = 'active' AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at IS NOT NULL AND deleted_at >= created_at)
    )
);

INSERT INTO agent_run_sequential_composition_presets_v0038 (
    preset_id,
    family,
    display_name,
    agent_provider_id,
    agent_provider_plugin_id,
    model_provider_id,
    model_provider_plugin_id,
    model_id,
    memory_mode,
    memory_plugin_id,
    memory_recall_provider_id,
    memory_observe_provider_id,
    memory_scope_id,
    computer_resource_reference,
    image_generation_provider_id,
    image_generation_provider_plugin_id,
    image_generation_model_id,
    web_search_provider_id,
    web_search_provider_plugin_id,
    web_search_model_id,
    revision,
    status,
    created_at,
    updated_at,
    deleted_at
)
SELECT
    preset_id,
    family,
    display_name,
    agent_provider_id,
    agent_provider_plugin_id,
    model_provider_id,
    model_provider_plugin_id,
    model_id,
    memory_mode,
    memory_plugin_id,
    memory_recall_provider_id,
    memory_observe_provider_id,
    memory_scope_id,
    computer_resource_reference,
    image_generation_provider_id,
    image_generation_provider_plugin_id,
    image_generation_model_id,
    web_search_provider_id,
    web_search_provider_plugin_id,
    web_search_model_id,
    revision,
    status,
    created_at,
    updated_at,
    deleted_at
FROM agent_run_sequential_composition_presets;

DROP TABLE agent_run_sequential_composition_presets;

ALTER TABLE agent_run_sequential_composition_presets_v0038
RENAME TO agent_run_sequential_composition_presets;

CREATE INDEX agent_run_sequential_composition_presets_status_updated_idx
ON agent_run_sequential_composition_presets (status, updated_at, preset_id);

CREATE TABLE agent_run_sequential_composition_preset_default (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    preset_id TEXT NOT NULL REFERENCES agent_run_sequential_composition_presets(preset_id),
    preset_revision TEXT NOT NULL CHECK (
        typeof(preset_revision) = 'text'
        AND length(preset_revision) = 36
        AND substr(preset_revision, 1, 4) = 'rev_'
        AND substr(preset_revision, 5) NOT GLOB '*[^0123456789abcdef]*'
    ),
    set_at TEXT NOT NULL CHECK (
        typeof(set_at) = 'text'
        AND set_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    )
);

INSERT INTO agent_run_sequential_composition_preset_default (
    singleton, preset_id, preset_revision, set_at
)
SELECT singleton, preset_id, preset_revision, set_at
FROM migration_0038_sequential_composition_preset_default;

DROP TABLE migration_0038_sequential_composition_preset_default;

-- Additive ADR-148 v4 conversation-native-tool sequential contract profiles.
-- This forward migration preserves already-durable v1/v2/v3 conversation and
-- execution state while admitting only the two exact v4/profile-v2-schema pairings.

-- Expand durable conversation turns to the two conversation-specific sequential
-- profiles while preserving every row, attachment, authority binding, presenter
-- binding, index, and immutability trigger from migrations 0029 through 0031.

ALTER TABLE conversation_agent_turn_attachments
RENAME TO conversation_agent_turn_attachments_v38;

ALTER TABLE conversation_agent_turns RENAME TO conversation_agent_turns_v38;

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
        'agent.run.sequential.conversation_contextual_tools_trusted_host.v5'
    )),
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
                'agent.run.sequential.conversation_contextual_tools_trusted_host.v5'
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
FROM conversation_agent_turns_v38;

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
SELECT * FROM conversation_agent_turn_attachments_v38;

DROP TABLE conversation_agent_turn_attachments_v38;
DROP TABLE conversation_agent_turns_v38;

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
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v5'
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
                'agent.run.sequential.conversation_contextual_tools_trusted_host.v5'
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

-- Rebuild the sequential delegation projection so the exact conversation
-- profiles remain valid after challenge consumption. All dependent rows are
-- staged and restored with their existing constraints and triggers intact.

CREATE TABLE migration_0038_sequential_delegations AS
SELECT * FROM agent_run_sequential_delegations;

CREATE TABLE migration_0038_sequential_challenges AS
SELECT * FROM agent_run_sequential_supervised_challenges;

CREATE TABLE migration_0038_sequential_move_prefixes AS
SELECT * FROM agent_run_sequential_move_prefixes;

CREATE TABLE migration_0038_sequential_operations AS
SELECT * FROM agent_run_sequential_computer_operations;

CREATE TABLE migration_0038_sequential_operation_approvals AS
SELECT * FROM agent_run_sequential_computer_operation_approvals;

DROP TRIGGER agent_run_sequential_delegations_delete_forbidden;
DROP TRIGGER agent_run_sequential_delegations_insert_coherence;
DROP TRIGGER agent_run_sequential_move_prefix_initialize;
DROP TRIGGER agent_run_sequential_computer_operations_insert_coherence;
DROP TRIGGER computer_execution_run_delegated_reservation_acquire;
DROP TRIGGER agent_run_sequential_computer_approvals_insert_coherence;
DROP TRIGGER IF EXISTS agent_run_sequential_challenges_legacy_schema_insert;

DELETE FROM agent_run_sequential_computer_operation_approvals;
DELETE FROM agent_run_sequential_computer_operations;
DELETE FROM agent_run_sequential_move_prefixes;
DELETE FROM agent_run_sequential_supervised_challenges;
DELETE FROM agent_run_sequential_delegations;

DROP TABLE agent_run_sequential_delegations;

CREATE TABLE agent_run_sequential_delegations (
    schema_id TEXT NOT NULL CHECK (schema_id = 'computer.execute.run_delegation.v1'),
    schema_version INTEGER NOT NULL CHECK (schema_version = 1),
    delegation_id TEXT NOT NULL PRIMARY KEY CHECK (
        length(delegation_id) = 36
        AND delegation_id = lower(delegation_id)
    ),
    challenge_id TEXT NOT NULL UNIQUE CHECK (
        length(challenge_id) = 36
        AND challenge_id = lower(challenge_id)
    ),
    invocation_id TEXT NOT NULL UNIQUE CHECK (
        length(invocation_id) = 36
        AND invocation_id = lower(invocation_id)
    ),
    job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id),
    run_id TEXT NOT NULL UNIQUE REFERENCES runs(id),
    delegation_scope_json TEXT NOT NULL CHECK (
        json_valid(delegation_scope_json)
        AND json_type(delegation_scope_json) = 'object'
        AND json_remove(
            delegation_scope_json,
            '$.schema_id', '$.schema_version', '$.delegation_id',
            '$.actor_id', '$.command_origin', '$.authority_scope',
            '$.challenge_id', '$.invocation_id', '$.job_id', '$.run_id',
            '$.execution_profile', '$.agent_binding_digest',
            '$.computer_binding_digest', '$.physical_resource_lock_id',
            '$.principal_digest', '$.policy_digest', '$.limits_digest',
            '$.predicate_count', '$.plan_commitment', '$.computer_output_flow_id',
            '$.allowance_total', '$.concurrency', '$.issued_at', '$.approved_at',
            '$.consumed_at', '$.expires_at'
        ) = '{}'
        AND json_extract(delegation_scope_json, '$.schema_id')
            = 'computer.execute.run_delegation_scope.v1'
        AND json_extract(delegation_scope_json, '$.schema_version') = 1
        AND json_extract(delegation_scope_json, '$.delegation_id') = delegation_id
        AND json_extract(delegation_scope_json, '$.challenge_id') = challenge_id
        AND json_extract(delegation_scope_json, '$.invocation_id') = invocation_id
        AND json_extract(delegation_scope_json, '$.job_id') = job_id
        AND json_extract(delegation_scope_json, '$.run_id') = run_id
        AND json_extract(delegation_scope_json, '$.actor_id') = 'local.node.operator'
        AND json_extract(delegation_scope_json, '$.command_origin') IN ('local.cli', 'local.http')
        AND json_type(delegation_scope_json, '$.authority_scope') = 'text'
        AND length(json_extract(delegation_scope_json, '$.authority_scope')) BETWEEN 1 AND 8192
        AND json_extract(delegation_scope_json, '$.execution_profile') IN (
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
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v5'
        )
        AND json_extract(delegation_scope_json, '$.computer_output_flow_id')
            = 'computer.output_to_agent_bound_model_and_local_operator.v1'
        AND json_type(delegation_scope_json, '$.predicate_count') = 'integer'
        AND json_extract(delegation_scope_json, '$.predicate_count') BETWEEN 1 AND 16
        AND json_type(delegation_scope_json, '$.allowance_total') = 'integer'
        AND json_extract(delegation_scope_json, '$.allowance_total') BETWEEN 1 AND 16
        AND json_extract(delegation_scope_json, '$.concurrency') = 1
        AND length(json_extract(delegation_scope_json, '$.plan_commitment')) = 76
        AND substr(json_extract(delegation_scope_json, '$.plan_commitment'), 1, 12)
            = 'hmac-sha256:'
        AND substr(json_extract(delegation_scope_json, '$.plan_commitment'), 13)
            NOT GLOB '*[^0-9a-f]*'
        AND length(json_extract(delegation_scope_json, '$.agent_binding_digest')) = 71
        AND length(json_extract(delegation_scope_json, '$.computer_binding_digest')) = 71
        AND length(json_extract(delegation_scope_json, '$.physical_resource_lock_id')) = 71
        AND length(json_extract(delegation_scope_json, '$.principal_digest')) = 71
        AND length(json_extract(delegation_scope_json, '$.policy_digest')) = 71
        AND length(json_extract(delegation_scope_json, '$.limits_digest')) = 71
        AND json_extract(delegation_scope_json, '$.issued_at')
            <= json_extract(delegation_scope_json, '$.approved_at')
        AND json_extract(delegation_scope_json, '$.approved_at')
            <= json_extract(delegation_scope_json, '$.consumed_at')
        AND json_extract(delegation_scope_json, '$.consumed_at')
            < json_extract(delegation_scope_json, '$.expires_at')
        AND unixepoch(json_extract(delegation_scope_json, '$.expires_at'))
            - unixepoch(json_extract(delegation_scope_json, '$.consumed_at'))
            BETWEEN 1 AND 3600
    ),
    delegation_scope_digest TEXT NOT NULL CHECK (
        length(delegation_scope_digest) = 71
        AND substr(delegation_scope_digest, 1, 7) = 'sha256:'
        AND substr(delegation_scope_digest, 8) NOT GLOB '*[^0-9a-f]*'
    ),
    state TEXT NOT NULL CHECK (
        state IN ('active', 'exhausted', 'expired', 'revoked', 'closed', 'quarantined')
    ),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision > 0),
    allowance_reserved INTEGER NOT NULL CHECK (
        typeof(allowance_reserved) = 'integer'
        AND allowance_reserved >= 0
        AND allowance_reserved <= json_extract(delegation_scope_json, '$.allowance_total')
    ),
    next_allowance_ordinal INTEGER NOT NULL CHECK (
        typeof(next_allowance_ordinal) = 'integer'
        AND next_allowance_ordinal = allowance_reserved + 1
    ),
    active_operation_id TEXT CHECK (
        active_operation_id IS NULL
        OR (length(active_operation_id) = 36 AND active_operation_id = lower(active_operation_id))
    ),
    state_changed_at TEXT NOT NULL CHECK (
        length(state_changed_at) = 20
        AND unixepoch(state_changed_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', state_changed_at) = state_changed_at
        AND state_changed_at >= json_extract(delegation_scope_json, '$.consumed_at')
    ),
    terminal_at TEXT CHECK (
        terminal_at IS NULL
        OR (
            length(terminal_at) = 20
            AND unixepoch(terminal_at) IS NOT NULL
            AND strftime('%Y-%m-%dT%H:%M:%SZ', terminal_at) = terminal_at
        )
    ),
    terminal_reason TEXT CHECK (
        terminal_reason IS NULL
        OR terminal_reason IN (
            'run_completed', 'run_failed', 'run_cancelled', 'computer_outcome_unknown'
        )
    ),
    CHECK (
        (state = 'active' AND allowance_reserved < json_extract(
            delegation_scope_json, '$.allowance_total'
        ))
        OR (state = 'exhausted' AND allowance_reserved = json_extract(
            delegation_scope_json, '$.allowance_total'
        ))
        OR (state = 'expired' AND allowance_reserved < json_extract(
            delegation_scope_json, '$.allowance_total'
        ))
        OR state IN ('revoked', 'closed', 'quarantined')
    ),
    CHECK (
        (
            state IN ('active', 'exhausted', 'expired', 'revoked')
            AND terminal_at IS NULL
            AND terminal_reason IS NULL
        )
        OR (
            state = 'closed'
            AND active_operation_id IS NULL
            AND terminal_at = state_changed_at
            AND terminal_reason IN ('run_completed', 'run_failed', 'run_cancelled')
        )
        OR (
            state = 'quarantined'
            AND active_operation_id IS NOT NULL
            AND terminal_at = state_changed_at
            AND terminal_reason = 'computer_outcome_unknown'
        )
    )
);

CREATE INDEX agent_run_sequential_delegations_state_idx
ON agent_run_sequential_delegations (state, state_changed_at, delegation_id);

INSERT INTO agent_run_sequential_delegations
SELECT * FROM migration_0038_sequential_delegations;

INSERT INTO agent_run_sequential_supervised_challenges
SELECT * FROM migration_0038_sequential_challenges;

INSERT INTO agent_run_sequential_move_prefixes
SELECT * FROM migration_0038_sequential_move_prefixes;

INSERT INTO agent_run_sequential_computer_operations
SELECT * FROM migration_0038_sequential_operations;

INSERT INTO agent_run_sequential_computer_operation_approvals
SELECT * FROM migration_0038_sequential_operation_approvals;

DROP TABLE migration_0038_sequential_operation_approvals;
DROP TABLE migration_0038_sequential_operations;
DROP TABLE migration_0038_sequential_move_prefixes;
DROP TABLE migration_0038_sequential_challenges;
DROP TABLE migration_0038_sequential_delegations;

CREATE TRIGGER agent_run_sequential_delegations_insert_coherence
BEFORE INSERT ON agent_run_sequential_delegations
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM jobs
        JOIN runs ON runs.job_id = jobs.id
        WHERE jobs.id = NEW.job_id
          AND runs.id = NEW.run_id
          AND jobs.job_type = 'agent.run.v1'
          AND jobs.state = 'running'
          AND runs.state = 'running'
          AND json_extract(jobs.payload_json, '$.schema_id')
              = 'agent.run.sequential.job_metadata.v1'
          AND json_extract(jobs.payload_json, '$.invocation_id') = NEW.invocation_id
          AND json_extract(jobs.payload_json, '$.delegation_id') = NEW.delegation_id
          AND json_extract(jobs.payload_json, '$.delegation_scope_digest')
              = NEW.delegation_scope_digest
          AND json_extract(jobs.payload_json, '$.plan_commitment')
              = json_extract(NEW.delegation_scope_json, '$.plan_commitment')
    ) THEN RAISE(ABORT, 'sequential delegation lifecycle is incoherent') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM moves WHERE moves.run_id = NEW.run_id
    ) THEN RAISE(ABORT, 'sequential delegation initialization must have zero moves') END;
END;

CREATE TRIGGER agent_run_sequential_move_prefix_initialize
AFTER INSERT ON agent_run_sequential_delegations
BEGIN
    INSERT INTO agent_run_sequential_move_prefixes (
        delegation_id, run_id, move_count, last_move_id, last_move_state
    ) VALUES (NEW.delegation_id, NEW.run_id, 0, NULL, NULL);
END;

CREATE TRIGGER agent_run_sequential_delegations_scope_immutable
BEFORE UPDATE OF
    schema_id, schema_version, delegation_id, challenge_id, invocation_id,
    job_id, run_id, delegation_scope_json, delegation_scope_digest
ON agent_run_sequential_delegations
BEGIN
    SELECT RAISE(ABORT, 'sequential delegation scope is immutable');
END;

CREATE TRIGGER agent_run_sequential_delegations_revision_discipline
BEFORE UPDATE ON agent_run_sequential_delegations
BEGIN
    SELECT CASE WHEN OLD.state IN ('closed', 'quarantined')
        THEN RAISE(ABORT, 'terminal sequential delegation cannot change') END;
    SELECT CASE WHEN NEW.revision != OLD.revision + 1
        THEN RAISE(ABORT, 'sequential delegation revision must increment once') END;
    SELECT CASE WHEN NEW.state_changed_at < OLD.state_changed_at
        THEN RAISE(ABORT, 'sequential delegation time cannot move backwards') END;
    SELECT CASE WHEN NEW.allowance_reserved < OLD.allowance_reserved
        THEN RAISE(ABORT, 'sequential delegation allowance cannot be refunded') END;
END;

CREATE TRIGGER agent_run_sequential_delegations_delete_forbidden
BEFORE DELETE ON agent_run_sequential_delegations
BEGIN
    SELECT RAISE(ABORT, 'sequential delegation records are durable');
END;

CREATE TRIGGER agent_run_sequential_computer_operations_insert_coherence
BEFORE INSERT ON agent_run_sequential_computer_operations
BEGIN
    SELECT CASE WHEN NEW.state != 'intent_recorded'
        THEN RAISE(ABORT, 'new run-delegated computer operation must record intent') END;
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM agent_run_sequential_delegations AS delegations
        JOIN jobs ON jobs.id = delegations.job_id
        JOIN runs ON runs.id = delegations.run_id
        JOIN moves ON moves.id = NEW.move_id
        JOIN events ON events.id = NEW.intent_event_id
        WHERE delegations.delegation_id = NEW.delegation_id
          AND delegations.invocation_id = NEW.invocation_id
          AND delegations.job_id = NEW.job_id
          AND delegations.run_id = NEW.run_id
          AND delegations.delegation_scope_digest = NEW.delegation_scope_digest
          AND delegations.active_operation_id = NEW.operation_id
          AND delegations.allowance_reserved = NEW.allowance_ordinal
          AND delegations.next_allowance_ordinal = NEW.allowance_ordinal + 1
          AND delegations.state IN ('active', 'exhausted')
          AND json_extract(delegations.delegation_scope_json, '$.physical_resource_lock_id')
              = NEW.physical_resource_lock_id
          AND json_extract(delegations.delegation_scope_json, '$.computer_binding_digest')
              = NEW.binding_digest
          AND json_extract(delegations.delegation_scope_json, '$.policy_digest')
              = NEW.policy_digest
          AND json_extract(delegations.delegation_scope_json, '$.limits_digest')
              = NEW.limits_digest
          AND json_extract(delegations.delegation_scope_json, '$.plan_commitment')
              = NEW.plan_commitment
          AND jobs.id = NEW.job_id
          AND jobs.job_type = 'agent.run.v1'
          AND jobs.state = 'running'
          AND runs.id = NEW.run_id
          AND runs.job_id = NEW.job_id
          AND runs.state = 'running'
          AND moves.run_id = NEW.run_id
          AND moves.sequence = NEW.move_sequence
          AND moves.move_type = 'agent.run.computer_execution.v1'
          AND moves.state = 'running'
          AND events.event_type
              = 'kernel.computer.execution.run_delegated.intent_recorded'
          AND events.source = 'kernel.computer.execution'
          AND json_extract(events.payload_json, '$.schema_id')
              = 'computer.execute.intent.run_delegated.v1'
          AND json_extract(events.payload_json, '$.schema_version') = 1
          AND json_extract(events.payload_json, '$.operation_id') = NEW.operation_id
          AND json_extract(events.payload_json, '$.invocation_id') = NEW.invocation_id
          AND json_extract(events.payload_json, '$.job_id') = NEW.job_id
          AND json_extract(events.payload_json, '$.run_id') = NEW.run_id
          AND json_extract(events.payload_json, '$.move_id') = NEW.move_id
          AND json_extract(events.payload_json, '$.move_sequence') = NEW.move_sequence
          AND json_extract(events.payload_json, '$.delegation_id') = NEW.delegation_id
          AND json_extract(events.payload_json, '$.delegation_scope_digest')
              = NEW.delegation_scope_digest
          AND json_extract(events.payload_json, '$.allowance_ordinal')
              = NEW.allowance_ordinal
          AND json_extract(events.payload_json, '$.physical_resource_lock_id')
              = NEW.physical_resource_lock_id
          AND json_extract(events.payload_json, '$.plan_commitment')
              = NEW.plan_commitment
          AND json_extract(events.payload_json, '$.operation_request_commitment')
              = NEW.operation_request_commitment
          AND json_extract(events.payload_json, '$.recorded_at') = NEW.created_at
    ) THEN RAISE(ABORT, 'run-delegated computer intent projection is incoherent') END;
END;

CREATE TRIGGER computer_execution_run_delegated_reservation_acquire
AFTER INSERT ON agent_run_sequential_computer_operations
WHEN NEW.state = 'intent_recorded'
BEGIN
    INSERT INTO computer_execution_physical_resource_reservations (
        physical_resource_lock_id,
        operation_schema_id,
        operation_id,
        reserved_at
    ) VALUES (
        NEW.physical_resource_lock_id,
        NEW.schema_id,
        NEW.operation_id,
        NEW.created_at
    );
END;

CREATE TRIGGER agent_run_sequential_computer_approvals_insert_coherence
BEFORE INSERT ON agent_run_sequential_computer_operation_approvals
BEGIN
    SELECT CASE WHEN NEW.state != 'prepared'
        THEN RAISE(ABORT, 'new computer operation approval must be prepared') END;
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM agent_run_sequential_delegations AS delegation
        JOIN jobs ON jobs.id = delegation.job_id
        JOIN runs ON runs.id = delegation.run_id
        WHERE delegation.delegation_id = NEW.delegation_id
          AND delegation.invocation_id = NEW.invocation_id
          AND delegation.job_id = NEW.job_id
          AND delegation.run_id = NEW.run_id
          AND delegation.state = 'active'
          AND delegation.revision = NEW.expected_delegation_revision
          AND delegation.active_operation_id IS NULL
          AND delegation.allowance_reserved
              < json_extract(delegation.delegation_scope_json, '$.allowance_total')
          AND delegation.next_allowance_ordinal = NEW.prospective_allowance_ordinal
          AND NEW.predicate_ordinal
              <= json_extract(delegation.delegation_scope_json, '$.predicate_count')
          AND NEW.issued_at >= delegation.state_changed_at
          AND NEW.issued_at
              < json_extract(delegation.delegation_scope_json, '$.expires_at')
          AND NEW.expires_at
              <= json_extract(delegation.delegation_scope_json, '$.expires_at')
          AND NOT EXISTS (
              SELECT 1
              FROM computer_execution_physical_resource_reservations AS reservation
              WHERE reservation.physical_resource_lock_id = json_extract(
                  delegation.delegation_scope_json,
                  '$.physical_resource_lock_id'
              )
          )
          AND jobs.job_type = 'agent.run.v1'
          AND jobs.state = 'running'
          AND runs.job_id = NEW.job_id
          AND runs.state = 'running'
    ) THEN RAISE(ABORT, 'computer operation approval T0 predicate failed') END;
END;

-- Rebuild the sequential supervised-challenge projection with a closed current
-- profile/request-schema matrix. The legacy generic-contextual schema id
-- remains readable for sealed rows but is rejected for every new insert.

DROP TRIGGER agent_run_sequential_challenges_cross_profile_insert;
DROP TRIGGER computer_supervised_challenges_cross_profile_insert;
DROP TRIGGER agent_run_sequential_challenges_v2_display_insert;
DROP TRIGGER agent_run_sequential_challenges_transition_discipline;
DROP TRIGGER agent_run_sequential_challenges_consumed_coherence;
DROP TRIGGER IF EXISTS agent_run_sequential_challenges_legacy_schema_insert;

CREATE TABLE agent_run_sequential_supervised_challenges_v38 (
    schema_id TEXT NOT NULL CHECK (
        schema_id IN (
            'agent.run.supervised_challenge.sequential_trusted_host.v1',
            'agent.run.supervised_challenge.sequential_trusted_host.v2'
        )
    ),
    schema_version INTEGER NOT NULL,
    challenge_id TEXT NOT NULL PRIMARY KEY CHECK (
        length(challenge_id) = 36
        AND challenge_id = lower(challenge_id)
        AND challenge_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    invocation_id TEXT NOT NULL UNIQUE CHECK (
        length(invocation_id) = 36
        AND invocation_id = lower(invocation_id)
        AND invocation_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    execution_profile TEXT NOT NULL CHECK (
        execution_profile IN (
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
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v5'
        )
    ),
    state TEXT NOT NULL CHECK (
        state IN ('prepared', 'approved', 'consumed', 'expired', 'invalidated')
    ),
    actor_id TEXT NOT NULL CHECK (actor_id = 'local.node.operator'),
    command_name TEXT NOT NULL CHECK (command_name = 'kernel.agent_runs.invoke'),
    command_origin TEXT NOT NULL CHECK (command_origin IN ('local.cli', 'local.http')),
    authority_scope TEXT NOT NULL CHECK (
        length(CAST(authority_scope AS BLOB)) BETWEEN 1 AND 8192
        AND instr(authority_scope, char(0)) = 0
        AND authority_scope = trim(authority_scope)
    ),
    presenter_id TEXT NOT NULL CHECK (
        presenter_id IN (
            'agent.run.presenter.local_cli_controlling_tty.v1',
            'agent.run.presenter.local_web_shell.v1'
        )
    ),
    approval_method TEXT NOT NULL CHECK (
        approval_method IN (
            'agent.run.approval.controlling_tty_exact_phrase.v1',
            'agent.run.approval.local_web_shell_explicit_action.v1'
        )
    ),
    warning_id TEXT NOT NULL,
    presenter_nonce TEXT NOT NULL UNIQUE CHECK (
        length(presenter_nonce) = 43
        AND presenter_nonce
            NOT GLOB '*[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-]*'
    ),
    presenter_session_id TEXT CHECK (
        presenter_session_id IS NULL
        OR (
            length(presenter_session_id) = 36
            AND presenter_session_id = lower(presenter_session_id)
            AND presenter_session_id NOT GLOB '*[^0123456789abcdef-]*'
        )
    ),
    host_generation_id TEXT NOT NULL CHECK (
        length(host_generation_id) = 36
        AND host_generation_id = lower(host_generation_id)
        AND host_generation_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    agent_provider_id TEXT NOT NULL CHECK (
        length(CAST(agent_provider_id AS BLOB)) BETWEEN 1 AND 255
        AND instr(agent_provider_id, char(0)) = 0
    ),
    agent_provider_plugin_id TEXT NOT NULL CHECK (
        length(CAST(agent_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
        AND instr(agent_provider_plugin_id, char(0)) = 0
    ),
    agent_runtime_artifact_revision TEXT NOT NULL CHECK (
        length(agent_runtime_artifact_revision) = 71
        AND substr(agent_runtime_artifact_revision, 1, 7) = 'sha256:'
        AND substr(agent_runtime_artifact_revision, 8)
            NOT GLOB '*[^0123456789abcdef]*'
    ),
    model_provider_id TEXT NOT NULL CHECK (
        length(CAST(model_provider_id AS BLOB)) BETWEEN 1 AND 255
        AND instr(model_provider_id, char(0)) = 0
    ),
    model_provider_plugin_id TEXT NOT NULL CHECK (
        length(CAST(model_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
        AND instr(model_provider_plugin_id, char(0)) = 0
    ),
    model_id TEXT NOT NULL CHECK (
        length(CAST(model_id AS BLOB)) BETWEEN 1 AND 255
        AND instr(model_id, char(0)) = 0
    ),
    model_provider_class TEXT NOT NULL CHECK (
        length(CAST(model_provider_class AS BLOB)) BETWEEN 1 AND 255
        AND instr(model_provider_class, char(0)) = 0
    ),
    model_data_egress_class TEXT NOT NULL CHECK (
        length(CAST(model_data_egress_class AS BLOB)) BETWEEN 1 AND 255
        AND instr(model_data_egress_class, char(0)) = 0
    ),
    memory_mode TEXT NOT NULL CHECK (memory_mode IN ('disabled', 'bound')),
    memory_plugin_id TEXT,
    memory_recall_provider_id TEXT,
    memory_observe_provider_id TEXT,
    memory_scope_id TEXT,
    resource_reference TEXT NOT NULL CHECK (
        length(resource_reference) = 36
        AND resource_reference = lower(resource_reference)
        AND resource_reference NOT GLOB '*[^0123456789abcdef-]*'
    ),
    resource_descriptor_digest TEXT NOT NULL CHECK (
        length(resource_descriptor_digest) = 71
        AND substr(resource_descriptor_digest, 1, 7) = 'sha256:'
        AND substr(resource_descriptor_digest, 8)
            NOT GLOB '*[^0123456789abcdef]*'
    ),
    principal_class TEXT NOT NULL CHECK (principal_class = 'current_user'),
    agent_binding_digest TEXT NOT NULL CHECK (
        length(agent_binding_digest) = 71
        AND substr(agent_binding_digest, 1, 7) = 'sha256:'
        AND substr(agent_binding_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    computer_binding_digest TEXT NOT NULL CHECK (
        length(computer_binding_digest) = 71
        AND substr(computer_binding_digest, 1, 7) = 'sha256:'
        AND substr(computer_binding_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    physical_resource_lock_id TEXT NOT NULL CHECK (
        length(physical_resource_lock_id) = 71
        AND substr(physical_resource_lock_id, 1, 7) = 'sha256:'
        AND substr(physical_resource_lock_id, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    policy_digest TEXT NOT NULL CHECK (
        length(policy_digest) = 71
        AND substr(policy_digest, 1, 7) = 'sha256:'
        AND substr(policy_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    limits_digest TEXT NOT NULL CHECK (
        length(limits_digest) = 71
        AND substr(limits_digest, 1, 7) = 'sha256:'
        AND substr(limits_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    predicate_count INTEGER NOT NULL CHECK (predicate_count BETWEEN 1 AND 16),
    computer_output_flow_id TEXT NOT NULL CHECK (
        computer_output_flow_id
            = 'computer.output_to_agent_bound_model_and_local_operator.v1'
    ),
    concurrency INTEGER NOT NULL CHECK (concurrency = 1),
    plan_commitment TEXT NOT NULL UNIQUE CHECK (
        length(plan_commitment) = 76
        AND substr(plan_commitment, 1, 12) = 'hmac-sha256:'
        AND substr(plan_commitment, 13) NOT GLOB '*[^0123456789abcdef]*'
    ),
    fingerprint TEXT NOT NULL CHECK (
        length(fingerprint) = 16
        AND fingerprint NOT GLOB '*[^0123456789abcdef]*'
        AND fingerprint = substr(plan_commitment, 13, 16)
    ),
    request_schema_id TEXT NOT NULL CHECK (
        (
            execution_profile = 'agent.run.sequential.trusted_host.v1'
            AND request_schema_id = 'agent.run.request.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.contextual_trusted_host.v1'
            AND request_schema_id = 'agent.run.contextual.request.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.contextual_trusted_host.v1'
            AND request_schema_id = 'agent.run.request.sequential_contextual.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_trusted_host.v1'
            AND request_schema_id = 'agent.run.request.sequential_conversation.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_contextual_trusted_host.v1'
            AND request_schema_id = 'agent.run.request.sequential_conversation_contextual.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_tools_trusted_host.v2'
            AND request_schema_id = 'agent.run.request.sequential_conversation.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_contextual_tools_trusted_host.v2'
            AND request_schema_id = 'agent.run.request.sequential_conversation_contextual.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_tools_trusted_host.v3'
            AND request_schema_id = 'agent.run.request.sequential_conversation.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_contextual_tools_trusted_host.v3'
            AND request_schema_id = 'agent.run.request.sequential_conversation_contextual.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_tools_trusted_host.v4'
            AND request_schema_id = 'agent.run.request.sequential_conversation.v2'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_contextual_tools_trusted_host.v4'
            AND request_schema_id = 'agent.run.request.sequential_conversation_contextual.v2'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_contextual_tools_trusted_host.v5'
            AND request_schema_id = 'agent.run.request.sequential_conversation_contextual.v3'
        )
    ),
    computer_allowance INTEGER NOT NULL CHECK (computer_allowance BETWEEN 1 AND 16),
    delegation_lifetime_seconds INTEGER NOT NULL CHECK (
        delegation_lifetime_seconds BETWEEN 1 AND 3600
    ),
    issued_at TEXT NOT NULL CHECK (
        length(issued_at) = 20
        AND unixepoch(issued_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', issued_at) = issued_at
    ),
    expires_at TEXT NOT NULL CHECK (
        length(expires_at) = 20
        AND unixepoch(expires_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', expires_at) = expires_at
        AND unixepoch(expires_at) - unixepoch(issued_at) = 300
    ),
    state_changed_at TEXT NOT NULL CHECK (
        length(state_changed_at) = 20
        AND unixepoch(state_changed_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', state_changed_at) = state_changed_at
        AND state_changed_at >= issued_at
    ),
    approved_at TEXT CHECK (
        approved_at IS NULL
        OR (
            length(approved_at) = 20
            AND unixepoch(approved_at) IS NOT NULL
            AND strftime('%Y-%m-%dT%H:%M:%SZ', approved_at) = approved_at
        )
    ),
    consumed_at TEXT CHECK (
        consumed_at IS NULL
        OR (
            length(consumed_at) = 20
            AND unixepoch(consumed_at) IS NOT NULL
            AND strftime('%Y-%m-%dT%H:%M:%SZ', consumed_at) = consumed_at
        )
    ),
    job_id TEXT UNIQUE REFERENCES jobs(id) DEFERRABLE INITIALLY DEFERRED,
    run_id TEXT UNIQUE REFERENCES runs(id) DEFERRABLE INITIALLY DEFERRED,
    delegation_id TEXT UNIQUE
        REFERENCES agent_run_sequential_delegations(delegation_id)
        DEFERRABLE INITIALLY DEFERRED,
    invalidation_code TEXT CHECK (
        invalidation_code IS NULL
        OR invalidation_code IN (
            'expired', 'generation_changed', 'agent_binding_changed',
            'computer_binding_changed', 'policy_changed', 'limits_changed',
            'predicate_changed', 'presenter_denied', 'replaced',
            'memory_owner_unavailable', 'response_construction_changed'
        )
    ),
    response_construction_json TEXT,
    response_construction_display_digest TEXT,
    CHECK (
        (
            schema_id = 'agent.run.supervised_challenge.sequential_trusted_host.v1'
            AND schema_version = 1
            AND warning_id = 'agent.run.warning.trusted_host_delegation.v1'
            AND response_construction_json IS NULL
            AND response_construction_display_digest IS NULL
            AND invalidation_code IS NOT 'response_construction_changed'
        ) OR (
            schema_id = 'agent.run.supervised_challenge.sequential_trusted_host.v2'
            AND schema_version = 2
            AND warning_id = 'agent.run.warning.trusted_host_delegation.v2'
            AND response_construction_json IS NOT NULL
            AND length(CAST(response_construction_json AS BLOB)) BETWEEN 2 AND 262144
            AND json_valid(response_construction_json)
            AND json_type(response_construction_json) IS 'object'
            AND json(response_construction_json) IS response_construction_json
            AND response_construction_display_digest IS NOT NULL
            AND length(response_construction_display_digest) = 71
            AND substr(response_construction_display_digest, 1, 7) = 'sha256:'
            AND substr(response_construction_display_digest, 8)
                NOT GLOB '*[^0123456789abcdef]*'
        )
    ),
    CHECK (
        response_construction_json IS NULL
        OR (
            json_remove(
                response_construction_json,
                '$.schema_id', '$.schema_version', '$.profile_id', '$.profile_revision',
                '$.selection', '$.selection_digest', '$.source_adapter_id',
                '$.source_response_schema_id', '$.construction_port_id', '$.subject_id',
                '$.operator_capability_name', '$.operator_contract_id',
                '$.operator_contract_digest', '$.operator_request_schema_id',
                '$.operator_response_schema_id', '$.stages', '$.execution_location',
                '$.mediated_nested_effects', '$.containment', '$.purpose', '$.gate_id',
                '$.sink_contract_id', '$.sink_adapter_id', '$.command_result_schema_id',
                '$.failure_policy', '$.fallback_policy', '$.retry_policy'
            ) IS '{}'
            AND json_extract(response_construction_json, '$.schema_id')
                IS 'agent.run.sequential.response_construction_display.v1'
            AND json_extract(response_construction_json, '$.schema_version') IS 1
            AND json_extract(response_construction_json, '$.profile_id')
                IS 'agent.run.sequential.response_construction.explicit.v1'
            AND json_extract(response_construction_json, '$.profile_revision')
                IS 'sha256:794fa721ff2d1c64b192363c414a4b94b81be43c606edc39114f560f55d59596'
            AND json_extract(response_construction_json, '$.source_adapter_id')
                IS 'agent.run.sequential.response_source.v1'
            AND json_extract(response_construction_json, '$.source_response_schema_id')
                IS 'agent.run.sequential.response.v1'
            AND json_extract(response_construction_json, '$.construction_port_id')
                IS 'agent.run.sequential.response.before_disclosure.v1'
            AND json_extract(response_construction_json, '$.subject_id')
                IS 'agent.run.sequential.public_text_subject.v1'
            AND json_extract(response_construction_json, '$.operator_capability_name')
                IS 'agent.run.sequential.response.transform'
            AND json_extract(response_construction_json, '$.operator_contract_id')
                IS 'agent.run.sequential.response.transform.public_text.v1'
            AND json_extract(response_construction_json, '$.operator_contract_digest')
                IS 'sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b'
            AND json_extract(response_construction_json, '$.operator_request_schema_id')
                IS 'agent.run.sequential.response.transform.request.public_text.v1'
            AND json_extract(response_construction_json, '$.operator_response_schema_id')
                IS 'agent.run.sequential.response.transform.response.public_text.v1'
            AND json_type(response_construction_json, '$.selection') IS 'object'
            AND json_type(response_construction_json, '$.stages') IS 'array'
            AND json_array_length(response_construction_json, '$.stages') BETWEEN 0 AND 32
            AND json_array_length(response_construction_json, '$.stages')
                = json_array_length(
                    response_construction_json,
                    '$.selection.operator_provider_ids'
                )
            AND json_extract(response_construction_json, '$.execution_location')
                IS 'local_same_process'
            AND json_extract(response_construction_json, '$.mediated_nested_effects') IS 'none'
            AND json_extract(response_construction_json, '$.containment') IS 'none'
            AND json_extract(response_construction_json, '$.purpose')
                IS 'Transform the current public response candidate before mandatory host disclosure gating.'
            AND json_extract(response_construction_json, '$.gate_id')
                IS 'agent.run.sequential.public_response_gate.v1'
            AND json_extract(response_construction_json, '$.sink_contract_id')
                IS 'agent.run.sequential.public_response_disclosure.v1'
            AND (
                (command_origin = 'local.cli' AND json_extract(
                    response_construction_json, '$.sink_adapter_id'
                ) IS 'agent.run.sequential.public_response_sink.local_cli.v1')
                OR (command_origin = 'local.http' AND json_extract(
                    response_construction_json, '$.sink_adapter_id'
                ) IS 'agent.run.sequential.public_response_sink.local_http.v1')
            )
            AND json_extract(response_construction_json, '$.command_result_schema_id')
                IS 'agent.run.sequential.command_result.v2'
            AND json_extract(response_construction_json, '$.failure_policy') IS 'withhold'
            AND json_extract(response_construction_json, '$.fallback_policy') IS 'none'
            AND json_extract(response_construction_json, '$.retry_policy') IS 'none'
        )
    ),
    CHECK (
        response_construction_json IS NULL
        OR (
            json_remove(
                json_extract(response_construction_json, '$.selection'),
                '$.schema_id', '$.schema_version', '$.operator_provider_ids'
            ) IS '{}'
            AND json_extract(response_construction_json, '$.selection.schema_id')
                IS 'agent.run.sequential.response_construction_selection.v1'
            AND json_extract(response_construction_json, '$.selection.schema_version') IS 1
            AND json_type(
                response_construction_json,
                '$.selection.operator_provider_ids'
            ) IS 'array'
            AND json_array_length(
                response_construction_json,
                '$.selection.operator_provider_ids'
            ) BETWEEN 0 AND 32
        )
    ),
    CHECK (
        (
            presenter_session_id IS NULL
            AND presenter_id = 'agent.run.presenter.local_cli_controlling_tty.v1'
            AND approval_method
                = 'agent.run.approval.controlling_tty_exact_phrase.v1'
        ) OR (
            command_origin = 'local.http'
            AND presenter_session_id IS NOT NULL
            AND presenter_id = 'agent.run.presenter.local_web_shell.v1'
            AND approval_method
                = 'agent.run.approval.local_web_shell_explicit_action.v1'
        )
    ),
    CHECK (
        (
            memory_mode = 'disabled'
            AND memory_plugin_id IS NULL
            AND memory_recall_provider_id IS NULL
            AND memory_observe_provider_id IS NULL
            AND memory_scope_id IS NULL
        ) OR (
            memory_mode = 'bound'
            AND memory_plugin_id IS NOT NULL
            AND memory_recall_provider_id IS NOT NULL
            AND memory_observe_provider_id IS NOT NULL
            AND memory_scope_id IS NOT NULL
        )
    ),
    CHECK (
        (
            state = 'prepared'
            AND state_changed_at = issued_at
            AND state_changed_at < expires_at
            AND approved_at IS NULL
            AND consumed_at IS NULL
            AND job_id IS NULL
            AND run_id IS NULL
            AND delegation_id IS NULL
            AND invalidation_code IS NULL
        ) OR (
            state = 'approved'
            AND approved_at = state_changed_at
            AND approved_at < expires_at
            AND consumed_at IS NULL
            AND job_id IS NULL
            AND run_id IS NULL
            AND delegation_id IS NULL
            AND invalidation_code IS NULL
        ) OR (
            state = 'consumed'
            AND approved_at IS NOT NULL
            AND consumed_at = state_changed_at
            AND approved_at <= consumed_at
            AND consumed_at < expires_at
            AND job_id IS NOT NULL
            AND run_id IS NOT NULL
            AND delegation_id IS NOT NULL
            AND invalidation_code IS NULL
        ) OR (
            state = 'expired'
            AND state_changed_at >= expires_at
            AND consumed_at IS NULL
            AND job_id IS NULL
            AND run_id IS NULL
            AND delegation_id IS NULL
            AND invalidation_code = 'expired'
            AND (approved_at IS NULL OR approved_at <= state_changed_at)
        ) OR (
            state = 'invalidated'
            AND state_changed_at < expires_at
            AND consumed_at IS NULL
            AND job_id IS NULL
            AND run_id IS NULL
            AND delegation_id IS NULL
            AND invalidation_code IS NOT NULL
            AND invalidation_code != 'expired'
            AND (approved_at IS NULL OR approved_at <= state_changed_at)
            AND (
                invalidation_code != 'memory_owner_unavailable'
                OR memory_mode = 'bound'
            )
        )
    )
);

INSERT INTO agent_run_sequential_supervised_challenges_v38 (
    schema_id, schema_version, challenge_id, invocation_id, execution_profile,
    state, actor_id, command_name, command_origin, authority_scope, presenter_id,
    approval_method, warning_id, presenter_nonce, presenter_session_id,
    host_generation_id, agent_provider_id, agent_provider_plugin_id,
    agent_runtime_artifact_revision, model_provider_id, model_provider_plugin_id,
    model_id, model_provider_class, model_data_egress_class, memory_mode,
    memory_plugin_id, memory_recall_provider_id, memory_observe_provider_id,
    memory_scope_id, resource_reference, resource_descriptor_digest,
    principal_class, agent_binding_digest, computer_binding_digest,
    physical_resource_lock_id, policy_digest, limits_digest, predicate_count,
    computer_output_flow_id, concurrency, plan_commitment, fingerprint,
    request_schema_id, computer_allowance, delegation_lifetime_seconds,
    issued_at, expires_at, state_changed_at, approved_at, consumed_at,
    job_id, run_id, delegation_id, invalidation_code,
    response_construction_json, response_construction_display_digest
)
SELECT
    schema_id, schema_version, challenge_id, invocation_id, execution_profile,
    state, actor_id, command_name, command_origin, authority_scope, presenter_id,
    approval_method, warning_id, presenter_nonce, presenter_session_id,
    host_generation_id, agent_provider_id, agent_provider_plugin_id,
    agent_runtime_artifact_revision, model_provider_id, model_provider_plugin_id,
    model_id, model_provider_class, model_data_egress_class, memory_mode,
    memory_plugin_id, memory_recall_provider_id, memory_observe_provider_id,
    memory_scope_id, resource_reference, resource_descriptor_digest,
    principal_class, agent_binding_digest, computer_binding_digest,
    physical_resource_lock_id, policy_digest, limits_digest, predicate_count,
    computer_output_flow_id, concurrency, plan_commitment, fingerprint,
    request_schema_id, computer_allowance, delegation_lifetime_seconds,
    issued_at, expires_at, state_changed_at, approved_at, consumed_at,
    job_id, run_id, delegation_id, invalidation_code,
    response_construction_json, response_construction_display_digest
FROM agent_run_sequential_supervised_challenges;

DROP TABLE agent_run_sequential_supervised_challenges;

ALTER TABLE agent_run_sequential_supervised_challenges_v38
RENAME TO agent_run_sequential_supervised_challenges;

CREATE UNIQUE INDEX agent_run_sequential_challenges_active_scope_resource_uq
ON agent_run_sequential_supervised_challenges (
    authority_scope, physical_resource_lock_id
)
WHERE state IN ('prepared', 'approved');

CREATE INDEX agent_run_sequential_challenges_state_expiry_idx
ON agent_run_sequential_supervised_challenges (
    state, expires_at, challenge_id
)
WHERE state IN ('prepared', 'approved');

CREATE TRIGGER agent_run_sequential_challenges_cross_profile_insert
BEFORE INSERT ON agent_run_sequential_supervised_challenges
BEGIN
    SELECT CASE WHEN EXISTS (
        SELECT 1
        FROM computer_supervised_challenges
        WHERE authority_scope = NEW.authority_scope
          AND physical_resource_lock_id = NEW.physical_resource_lock_id
          AND state IN ('prepared', 'approved')
    ) THEN RAISE(ABORT, 'supervised challenge tuple already active') END;
    SELECT CASE WHEN (
        (SELECT COUNT(*) FROM computer_supervised_challenges
            WHERE state IN ('prepared', 'approved'))
        + (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
            WHERE state IN ('prepared', 'approved'))
    ) >= 256 THEN RAISE(ABORT, 'supervised challenge active limit reached') END;
END;

CREATE TRIGGER computer_supervised_challenges_cross_profile_insert
BEFORE INSERT ON computer_supervised_challenges
BEGIN
    SELECT CASE WHEN EXISTS (
        SELECT 1
        FROM agent_run_sequential_supervised_challenges
        WHERE authority_scope = NEW.authority_scope
          AND physical_resource_lock_id = NEW.physical_resource_lock_id
          AND state IN ('prepared', 'approved')
    ) THEN RAISE(ABORT, 'supervised challenge tuple already active') END;
    SELECT CASE WHEN (
        (SELECT COUNT(*) FROM computer_supervised_challenges
            WHERE state IN ('prepared', 'approved'))
        + (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
            WHERE state IN ('prepared', 'approved'))
    ) >= 256 THEN RAISE(ABORT, 'supervised challenge active limit reached') END;
END;

-- SQL's JSON grammar cannot recompute the cryptographic display digest, so the
-- strict row adapter performs that check on every read and write. These guards
-- additionally prevent any direct writer from adding unallocated display or
-- stage fields, raw configuration, or non-identifier provider ids.
CREATE TRIGGER agent_run_sequential_challenges_v2_display_insert
BEFORE INSERT ON agent_run_sequential_supervised_challenges
WHEN NEW.schema_version = 2
BEGIN
    SELECT CASE WHEN EXISTS (
        SELECT 1
        FROM json_each(NEW.response_construction_json, '$.selection.operator_provider_ids')
        AS provider
        WHERE provider.type IS NOT 'text'
          OR length(CAST(provider.value AS BLOB)) NOT BETWEEN 1 AND 255
          OR provider.value GLOB '*[^a-z0-9._-]*'
          OR provider.value GLOB '*[._-][._-]*'
          OR substr(provider.value, 1, 1) GLOB '[._-]'
          OR substr(provider.value, -1, 1) GLOB '[._-]'
    ) THEN RAISE(ABORT, 'invalid construction provider selection') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1
        FROM json_each(NEW.response_construction_json, '$.stages') AS stage
        WHERE stage.type IS NOT 'object'
           OR json_remove(
                stage.value,
                '$.ordinal', '$.provider_id', '$.provider_plugin_id',
                '$.capability_name', '$.risk_class', '$.activated_manifest_digest',
                '$.runtime_artifact_revision', '$.steward_plugin_id', '$.contract_id',
                '$.contract_digest', '$.handler_shape', '$.configuration_digest'
           ) IS NOT '{}'
           OR json_extract(stage.value, '$.ordinal')
                IS NOT CAST(stage.key AS INTEGER) + 1
           OR json_extract(stage.value, '$.provider_id') IS NOT json_extract(
                NEW.response_construction_json,
                '$.selection.operator_provider_ids[' || stage.key || ']'
           )
           OR json_extract(stage.value, '$.capability_name')
                IS NOT 'agent.run.sequential.response.transform'
           OR json_extract(stage.value, '$.steward_plugin_id')
                IS NOT 'ai.branespace.core.agent_runtime'
           OR json_extract(stage.value, '$.contract_id')
                IS NOT 'agent.run.sequential.response.transform.public_text.v1'
           OR json_extract(stage.value, '$.contract_digest')
                IS NOT 'sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b'
           OR json_extract(stage.value, '$.handler_shape')
                IS NOT 'immutable_subject_transform.v1'
           OR json_extract(stage.value, '$.configuration_digest')
                IS NOT 'sha256:74535188a345f2109e368d691b2507e0aceb6fbac9211f4b2dd3285e1a1044a7'
    ) THEN RAISE(ABORT, 'invalid construction stage display') END;
END;

CREATE TRIGGER agent_run_sequential_challenges_transition_discipline
BEFORE UPDATE ON agent_run_sequential_supervised_challenges
BEGIN
    SELECT CASE WHEN OLD.state IN ('consumed', 'expired', 'invalidated')
        OR NEW.schema_id != OLD.schema_id
        OR NEW.schema_version != OLD.schema_version
        OR NEW.challenge_id != OLD.challenge_id
        OR NEW.invocation_id != OLD.invocation_id
        OR NEW.execution_profile != OLD.execution_profile
        OR NEW.actor_id != OLD.actor_id
        OR NEW.command_name != OLD.command_name
        OR NEW.command_origin != OLD.command_origin
        OR NEW.authority_scope != OLD.authority_scope
        OR NEW.presenter_id != OLD.presenter_id
        OR NEW.approval_method != OLD.approval_method
        OR NEW.warning_id != OLD.warning_id
        OR NEW.presenter_nonce != OLD.presenter_nonce
        OR NEW.presenter_session_id IS NOT OLD.presenter_session_id
        OR NEW.host_generation_id != OLD.host_generation_id
        OR NEW.agent_provider_id != OLD.agent_provider_id
        OR NEW.agent_provider_plugin_id != OLD.agent_provider_plugin_id
        OR NEW.agent_runtime_artifact_revision != OLD.agent_runtime_artifact_revision
        OR NEW.model_provider_id != OLD.model_provider_id
        OR NEW.model_provider_plugin_id != OLD.model_provider_plugin_id
        OR NEW.model_id != OLD.model_id
        OR NEW.model_provider_class != OLD.model_provider_class
        OR NEW.model_data_egress_class != OLD.model_data_egress_class
        OR NEW.memory_mode != OLD.memory_mode
        OR NEW.memory_plugin_id IS NOT OLD.memory_plugin_id
        OR NEW.memory_recall_provider_id IS NOT OLD.memory_recall_provider_id
        OR NEW.memory_observe_provider_id IS NOT OLD.memory_observe_provider_id
        OR NEW.memory_scope_id IS NOT OLD.memory_scope_id
        OR NEW.resource_reference != OLD.resource_reference
        OR NEW.resource_descriptor_digest != OLD.resource_descriptor_digest
        OR NEW.principal_class != OLD.principal_class
        OR NEW.agent_binding_digest != OLD.agent_binding_digest
        OR NEW.computer_binding_digest != OLD.computer_binding_digest
        OR NEW.physical_resource_lock_id != OLD.physical_resource_lock_id
        OR NEW.policy_digest != OLD.policy_digest
        OR NEW.limits_digest != OLD.limits_digest
        OR NEW.predicate_count != OLD.predicate_count
        OR NEW.computer_output_flow_id != OLD.computer_output_flow_id
        OR NEW.concurrency != OLD.concurrency
        OR NEW.plan_commitment != OLD.plan_commitment
        OR NEW.fingerprint != OLD.fingerprint
        OR NEW.request_schema_id != OLD.request_schema_id
        OR NEW.computer_allowance != OLD.computer_allowance
        OR NEW.delegation_lifetime_seconds != OLD.delegation_lifetime_seconds
        OR NEW.issued_at != OLD.issued_at
        OR NEW.expires_at != OLD.expires_at
        OR NEW.response_construction_json IS NOT OLD.response_construction_json
        OR NEW.response_construction_display_digest
            IS NOT OLD.response_construction_display_digest
        OR NEW.state_changed_at < OLD.state_changed_at
        OR (OLD.state = 'prepared' AND NEW.state NOT IN ('approved', 'expired', 'invalidated'))
        OR (OLD.state = 'approved' AND NEW.state NOT IN ('consumed', 'expired', 'invalidated'))
    THEN RAISE(ABORT, 'invalid sequential Run challenge transition') END;
END;

CREATE TRIGGER agent_run_sequential_challenges_consumed_coherence
BEFORE UPDATE ON agent_run_sequential_supervised_challenges
WHEN NEW.state = 'consumed'
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM agent_run_sequential_delegations AS delegation
        JOIN jobs ON jobs.id = delegation.job_id
        JOIN runs ON runs.id = delegation.run_id
        WHERE delegation.delegation_id = NEW.delegation_id
          AND delegation.challenge_id = NEW.challenge_id
          AND delegation.invocation_id = NEW.invocation_id
          AND delegation.job_id = NEW.job_id
          AND delegation.run_id = NEW.run_id
          AND json_extract(delegation.delegation_scope_json, '$.command_origin')
              = NEW.command_origin
          AND json_extract(delegation.delegation_scope_json, '$.authority_scope')
              = NEW.authority_scope
          AND json_extract(delegation.delegation_scope_json, '$.agent_binding_digest')
              = NEW.agent_binding_digest
          AND json_extract(delegation.delegation_scope_json, '$.computer_binding_digest')
              = NEW.computer_binding_digest
          AND json_extract(delegation.delegation_scope_json, '$.physical_resource_lock_id')
              = NEW.physical_resource_lock_id
          AND json_extract(delegation.delegation_scope_json, '$.policy_digest')
              = NEW.policy_digest
          AND json_extract(delegation.delegation_scope_json, '$.limits_digest')
              = NEW.limits_digest
          AND json_extract(delegation.delegation_scope_json, '$.predicate_count')
              = NEW.predicate_count
          AND json_extract(delegation.delegation_scope_json, '$.plan_commitment')
              = NEW.plan_commitment
          AND json_extract(delegation.delegation_scope_json, '$.allowance_total')
              = NEW.computer_allowance
          AND json_extract(delegation.delegation_scope_json, '$.issued_at')
              = NEW.issued_at
          AND json_extract(delegation.delegation_scope_json, '$.approved_at')
              = NEW.approved_at
          AND json_extract(delegation.delegation_scope_json, '$.consumed_at')
              = NEW.consumed_at
          AND unixepoch(json_extract(delegation.delegation_scope_json, '$.expires_at'))
              - unixepoch(NEW.consumed_at) = NEW.delegation_lifetime_seconds
          AND jobs.state = 'running'
          AND runs.state = 'running'
    ) THEN RAISE(ABORT, 'consumed sequential Run challenge lacks its lifecycle') END;
END;

CREATE TRIGGER agent_run_sequential_challenges_legacy_schema_insert
BEFORE INSERT ON agent_run_sequential_supervised_challenges
WHEN NEW.request_schema_id = 'agent.run.contextual.request.v1'
BEGIN
    SELECT RAISE(ABORT, 'legacy sequential request schema is preservation-only');
END;
