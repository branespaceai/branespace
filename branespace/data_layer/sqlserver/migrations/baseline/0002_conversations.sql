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
CREATE TABLE agent_run_model_only_composition_presets (
    preset_id nvarchar(39) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (REGEXP_LIKE(preset_id, '^preset_[0-9a-f]{32}$', 'c')),
    display_name nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (display_name=TRIM(display_name)),
    agent_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (agent_provider_id=TRIM(agent_provider_id)),
    agent_provider_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (agent_provider_plugin_id=TRIM(agent_provider_plugin_id)),
    model_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (model_provider_id=TRIM(model_provider_id)),
    model_provider_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (model_provider_plugin_id=TRIM(model_provider_plugin_id)),
    model_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (model_id=TRIM(model_id)),
    revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(revision, '^rev_[0-9a-f]{32}$', 'c')),
    status nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active','deleted')),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    deleted_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    CHECK (updated_at >= created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR
        (status='deleted' AND deleted_at IS NOT NULL AND deleted_at>=created_at))
)
/
CREATE UNIQUE INDEX agent_run_model_only_composition_presets_u1 ON agent_run_model_only_composition_presets(revision)
/
CREATE INDEX model_only_presets_status_updated_idx
    ON agent_run_model_only_composition_presets(status,updated_at,preset_id)
/
CREATE TABLE agent_run_model_only_composition_preset_default (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    preset_id nvarchar(39) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    preset_revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(preset_revision, '^rev_[0-9a-f]{32}$', 'c')),
    set_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (preset_id) REFERENCES agent_run_model_only_composition_presets(preset_id)
)
/
CREATE TABLE model_embedding_target_presets (
    preset_id nvarchar(45) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (REGEXP_LIKE(preset_id, '^embed_preset_[0-9a-f]{32}$', 'c')),
    display_name nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (display_name=TRIM(display_name)),
    embedding_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    embedding_provider_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    embedding_model_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(revision, '^rev_[0-9a-f]{32}$', 'c')),
    status nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active','deleted')),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    deleted_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    CHECK (updated_at >= created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR
        (status='deleted' AND deleted_at IS NOT NULL AND deleted_at>=created_at))
)
/
CREATE UNIQUE INDEX model_embedding_target_presets_u1 ON model_embedding_target_presets(revision)
/
CREATE INDEX embedding_presets_status_updated
    ON model_embedding_target_presets(status,updated_at,preset_id)
/
CREATE TABLE model_embedding_target_preset_default (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    preset_id nvarchar(45) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    preset_revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(preset_revision, '^rev_[0-9a-f]{32}$', 'c')),
    set_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (preset_id) REFERENCES model_embedding_target_presets(preset_id)
)
/
CREATE TABLE agent_run_sequential_composition_presets (
    preset_id nvarchar(39) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (REGEXP_LIKE(preset_id, '^preset_[0-9a-f]{32}$', 'c')),
    family nvarchar(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (family IN (
        'agent.run.composition_preset.sequential_trusted_host.v1',
        'agent.run.composition_preset.sequential_trusted_host.v2',
        'agent.run.composition_preset.sequential_trusted_host.v3',
        'agent.run.composition_preset.sequential_trusted_host.v4',
        'agent.run.composition_preset.sequential_trusted_host.v5',
        'agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
    )),
    display_name nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),display_name COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 128 AND display_name=TRIM(display_name)),
    agent_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),agent_provider_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    agent_provider_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),agent_provider_plugin_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    model_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),model_provider_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    model_provider_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),model_provider_plugin_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    model_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),model_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    memory_mode nvarchar(8) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (memory_mode IN ('disabled','bound')),
    memory_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8,
    memory_recall_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8,
    memory_observe_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8,
    memory_scope_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8,
    computer_resource_reference nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    computer_selection_id nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    image_generation_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8,
    image_generation_provider_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8,
    image_generation_model_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8,
    web_search_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8,
    web_search_provider_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8,
    web_search_model_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8,
    function_tool_binding_set_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (REGEXP_LIKE(function_tool_binding_set_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    function_tool_execution_profile nvarchar(100) COLLATE Latin1_General_100_BIN2_UTF8,
    CHECK (function_tool_execution_profile IS NULL OR (
        family='agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
        AND function_tool_execution_profile IN (
            'agent.run.sequential.conversation_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4'
        )
    )),
    revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(revision, '^rev_[0-9a-f]{32}$', 'c')),
    status nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active','deleted')),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    deleted_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    CHECK (updated_at>=created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR (status='deleted' AND deleted_at IS NOT NULL AND deleted_at>=created_at)),
    CHECK ((memory_mode='disabled' AND memory_plugin_id IS NULL AND memory_recall_provider_id IS NULL AND memory_observe_provider_id IS NULL AND memory_scope_id IS NULL)
        OR (memory_mode='bound' AND memory_plugin_id IS NOT NULL AND memory_recall_provider_id IS NOT NULL AND memory_observe_provider_id IS NOT NULL AND memory_scope_id IS NOT NULL)),
    CHECK ((family IN ('agent.run.composition_preset.sequential_trusted_host.v5','agent.run.composition_preset.sequential_function_tools_trusted_host.v1') AND computer_resource_reference IS NULL AND computer_selection_id IS NOT NULL AND REGEXP_LIKE(computer_selection_id, '^sha256:[0-9a-f]{64}$', 'c'))
        OR (family NOT IN ('agent.run.composition_preset.sequential_trusted_host.v5','agent.run.composition_preset.sequential_function_tools_trusted_host.v1') AND computer_resource_reference IS NOT NULL AND computer_selection_id IS NULL)),
    CHECK ((image_generation_provider_id IS NULL AND image_generation_provider_plugin_id IS NULL AND image_generation_model_id IS NULL)
        OR (image_generation_provider_id IS NOT NULL AND image_generation_provider_plugin_id IS NOT NULL AND image_generation_model_id IS NOT NULL)),
    CHECK ((web_search_provider_id IS NULL AND web_search_provider_plugin_id IS NULL AND web_search_model_id IS NULL)
        OR (web_search_provider_id IS NOT NULL AND web_search_provider_plugin_id IS NOT NULL AND web_search_model_id IS NOT NULL)),
    CHECK (family!='agent.run.composition_preset.sequential_trusted_host.v1' OR (image_generation_provider_id IS NULL AND web_search_provider_id IS NULL)),
    CHECK ((family='agent.run.composition_preset.sequential_function_tools_trusted_host.v1' AND function_tool_binding_set_digest IS NOT NULL)
        OR (family!='agent.run.composition_preset.sequential_function_tools_trusted_host.v1' AND function_tool_binding_set_digest IS NULL AND function_tool_execution_profile IS NULL))
)
/
CREATE UNIQUE INDEX agent_run_sequential_composition_presets_u1 ON agent_run_sequential_composition_presets(revision)
/
CREATE UNIQUE INDEX agent_run_sequential_composition_presets_u2 ON agent_run_sequential_composition_presets(preset_id,revision,family)
/
CREATE INDEX sequential_presets_status_updated ON agent_run_sequential_composition_presets (status,
    updated_at,
    preset_id)
/
CREATE TABLE agent_run_sequential_composition_preset_default (
    singleton BIGINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    preset_id nvarchar(39) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    preset_revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(preset_revision, '^rev_[0-9a-f]{32}$', 'c')),
    set_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (preset_id) REFERENCES agent_run_sequential_composition_presets(preset_id)
)
/
CREATE TABLE agent_run_function_tool_preset_bindings (
    preset_id nvarchar(39) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    preset_revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    preset_family nvarchar(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (preset_family='agent.run.composition_preset.sequential_function_tools_trusted_host.v1'),
    ordinal BIGINT NOT NULL CHECK (ordinal BETWEEN 1 AND 32),
    binding_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((binding_id)+N'#')-1)=36),
    source_class nvarchar(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (source_class IN ('typed_capability','remote_mcp')),
    binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(binding_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    binding_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(binding_json,VALUE)=1),
    PRIMARY KEY NONCLUSTERED(preset_id,preset_revision,ordinal),
    FOREIGN KEY(preset_id,preset_revision,preset_family) REFERENCES agent_run_sequential_composition_presets(preset_id,revision,family) ON DELETE CASCADE
)
/
CREATE UNIQUE INDEX agent_run_function_tool_preset_bindings_u1 ON agent_run_function_tool_preset_bindings(preset_id,preset_revision,binding_id)
/
CREATE TABLE routing_profiles (
    profile_id nvarchar(39) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT routing_profiles_uq_1 UNIQUE,
    status nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active','deleted')),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    deleted_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    display_name nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),display_name COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 128),
    router_provider_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),router_provider_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    router_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),router_plugin_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    router_manifest_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),router_manifest_digest COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 71),
    router_runtime_artifact_revision nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),router_runtime_artifact_revision COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    router_settings_revision nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(CONVERT(varchar(max),router_settings_revision COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT routing_profiles_uq_2 UNIQUE,
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (updated_at>=created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR (status='deleted' AND deleted_at IS NOT NULL AND deleted_at=updated_at))
)
/
CREATE TABLE local_managed_contexts (
    context_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    ownership_relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    local_principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    configuration_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((configuration_digest)+N'#')-1)=64),
    configuration_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(configuration_json,VALUE)=1),
    remote_principal_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    remote_private_space_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(6) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('active','left')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    joined_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (context_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (local_principal_id) REFERENCES branes(id),
    FOREIGN KEY (joined_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(context_id)<=72),
    CHECK (DATALENGTH(ownership_relation_id)<=72),
    CHECK (DATALENGTH(local_principal_id)<=72),
    CHECK (DATALENGTH(joined_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX local_managed_contexts_u1 ON local_managed_contexts(ownership_relation_id)
/
CREATE UNIQUE INDEX local_managed_contexts_u2 ON local_managed_contexts(joined_event_id)
/
CREATE UNIQUE INDEX local_managed_contexts_u3 ON local_managed_contexts(local_principal_id,configuration_digest,remote_principal_id,remote_private_space_id)
/
CREATE TABLE local_node_bindings (
    binding_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    context_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    local_principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    credential_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>=1),
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    prepared_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (binding_id) REFERENCES branes(id),
    FOREIGN KEY (context_id) REFERENCES local_managed_contexts(context_id),
    FOREIGN KEY (local_principal_id) REFERENCES branes(id),
    FOREIGN KEY (prepared_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(binding_id)<=72),
    CHECK (DATALENGTH(context_id)<=72),
    CHECK (DATALENGTH(local_principal_id)<=72),
    CHECK (DATALENGTH(prepared_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX local_node_bindings_u1 ON local_node_bindings(context_id)
/
CREATE UNIQUE INDEX local_node_bindings_u2 ON local_node_bindings(credential_id)
/
CREATE UNIQUE INDEX local_node_bindings_u3 ON local_node_bindings(prepared_event_id)
/
CREATE TABLE enrolled_nodes (
    node_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    ownership_relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    store_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    context_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    credential_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    verifier_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((verifier_digest)+N'#')-1)=64),
    state nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('active','revoked')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    enrollment_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (context_id,principal_id) REFERENCES managed_memberships(context_id,principal_id),
    FOREIGN KEY (node_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (enrollment_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(node_id)<=72),
    CHECK (DATALENGTH(ownership_relation_id)<=72),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(enrollment_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX enrolled_nodes_u1 ON enrolled_nodes(ownership_relation_id)
/
CREATE UNIQUE INDEX enrolled_nodes_u2 ON enrolled_nodes(credential_id)
/
CREATE UNIQUE INDEX enrolled_nodes_u3 ON enrolled_nodes(enrollment_event_id)
/
CREATE TABLE enrolled_node_credentials (
    credential_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    verifier_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((verifier_digest)+N'#')-1)=64),
    node_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    purpose nvarchar(22) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (purpose IN ('new_work','prior_attempt_evidence')),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (node_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(node_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX enrolled_node_credentials_u1 ON enrolled_node_credentials(verifier_digest)
/
CREATE TABLE prior_attempt_authorities (
    authority_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    node_relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    node_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    store_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    context_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    attempt_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    origin_generation nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    evidence_contract nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    credential_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    verifier_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((verifier_digest)+N'#')-1)=64),
    intake_state nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (intake_state IN ('active','revoked')),
    custody_state nvarchar(10) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (custody_state IN ('unresolved','settled','disposed')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    retained_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (authority_id) REFERENCES branes(id),
    FOREIGN KEY (node_relation_id) REFERENCES relations(id),
    FOREIGN KEY (node_id) REFERENCES enrolled_nodes(node_id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (retained_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(authority_id)<=72),
    CHECK (DATALENGTH(node_relation_id)<=72),
    CHECK (DATALENGTH(node_id)<=72),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(retained_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX prior_attempt_authorities_u1 ON prior_attempt_authorities(node_relation_id)
/
CREATE UNIQUE INDEX prior_attempt_authorities_u2 ON prior_attempt_authorities(credential_id)
/
CREATE UNIQUE INDEX prior_attempt_authorities_u3 ON prior_attempt_authorities(retained_event_id)
/
CREATE UNIQUE INDEX prior_attempt_authorities_u4 ON prior_attempt_authorities(store_id,history_id,node_id,operation_id,attempt_id)
/
CREATE TABLE origin_attempt_custody (
    custody_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    context_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    local_principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    store_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    node_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    attempt_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    custody_state nvarchar(10) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (custody_state IN ('unresolved','settled','disposed')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    prepared_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (custody_id) REFERENCES branes(id),
    FOREIGN KEY (context_id) REFERENCES local_managed_contexts(context_id),
    FOREIGN KEY (local_principal_id) REFERENCES branes(id),
    FOREIGN KEY (prepared_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(custody_id)<=72),
    CHECK (DATALENGTH(context_id)<=72),
    CHECK (DATALENGTH(local_principal_id)<=72),
    CHECK (DATALENGTH(prepared_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX origin_attempt_custody_u1 ON origin_attempt_custody(prepared_event_id)
/
CREATE UNIQUE INDEX origin_attempt_custody_u2 ON origin_attempt_custody(store_id,history_id,node_id,operation_id,attempt_id)
/
CREATE TABLE conversation_pending_inputs (
    input_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    session_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    [mode] nvarchar(5) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ([mode] IN ('queue','steer')),
    revision BIGINT NOT NULL CHECK (revision>0),
    state nvarchar(11) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('pending','dispatching','running','applied','held','completed','removed')),
    position BIGINT NOT NULL CHECK (position>0),
    command_object_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    request_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    target_turn_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
    turn_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
    reason nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (input_id) REFERENCES branes(id),
    FOREIGN KEY (session_id) REFERENCES branes(id),
    FOREIGN KEY (target_turn_id) REFERENCES branes(id),
    FOREIGN KEY (turn_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(input_id)<=72),
    CHECK (DATALENGTH(session_id)<=72),
    CHECK (DATALENGTH(target_turn_id)<=72),
    CHECK (DATALENGTH(turn_id)<=72),
    CHECK (DATALENGTH(latest_event_id)<=72)
)
/
CREATE INDEX pending_input_session_idx ON conversation_pending_inputs (session_id)
/
CREATE TABLE managed_pending_input_origins (
    input_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    session_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    store_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    context_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    node_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    enrollment_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (input_id) REFERENCES conversation_pending_inputs(input_id) ON DELETE CASCADE,
    FOREIGN KEY (session_id) REFERENCES branes(id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (node_id) REFERENCES enrolled_nodes(node_id),
    FOREIGN KEY (enrollment_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(input_id)<=72),
    CHECK (DATALENGTH(session_id)<=72),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(node_id)<=72),
    CHECK (DATALENGTH(enrollment_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX managed_pending_input_origins_u1 ON managed_pending_input_origins(source_event_id)
/
CREATE INDEX managed_origin_session_idx ON managed_pending_input_origins (session_id)
/
CREATE TABLE conversation_input_controls (
    session_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>0),
    paused TINYINT NOT NULL CHECK (paused IN (0,1)),
    reviewed_turn_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED (history_id,session_id),
    FOREIGN KEY (session_id) REFERENCES branes(id),
    FOREIGN KEY (reviewed_turn_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(session_id)<=72),
    CHECK (DATALENGTH(reviewed_turn_id)<=72),
    CHECK (DATALENGTH(latest_event_id)<=72)
)
/
CREATE UNIQUE INDEX conversation_input_controls_u1 ON conversation_input_controls(latest_event_id)
/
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
    CONSTRAINT scheduled_task_definitions_uq_1 UNIQUE NONCLUSTERED (schedule_id, definition_id),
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
CREATE TABLE private_conversation_deletions (
    conversation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(conversation_id)<=72),
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    conversation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    ownership_relation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    ownership_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    deletion_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    previous_revision BIGINT NOT NULL CHECK (previous_revision>0),
    command_origin nvarchar(12) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (command_origin IN ('local.cli','local.http','managed.http')),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (conversation_event_id) REFERENCES events(id),
    FOREIGN KEY (ownership_event_id) REFERENCES events(id),
    FOREIGN KEY (deletion_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(conversation_event_id)<=72),
    CHECK (DATALENGTH(ownership_event_id)<=72),
    CHECK (DATALENGTH(deletion_event_id)<=72)
)
/
CREATE UNIQUE INDEX private_conversation_deletions_u1 ON private_conversation_deletions(deletion_event_id)
/
CREATE INDEX private_deletion_scope ON private_conversation_deletions (principal_id,
    private_space_id,
    conversation_id)
/
CREATE TABLE conversation_agent_session_content_deletions (
    session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    content_object_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(content_object_id,'^[0-9a-f]{64}$','c')),
    deletion_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    created_at nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED (session_id,content_object_id),
    FOREIGN KEY (deletion_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(deletion_event_id)<=72)
)
/
CREATE INDEX conversation_deletion_created ON conversation_agent_session_content_deletions (created_at,
    session_id,
    content_object_id)
/
-- Scheduling retains only content-free deleted target references.
ALTER TABLE conversation_agent_turns ADD CONSTRAINT schedule_turn_parent_key UNIQUE NONCLUSTERED(turn_id, conversation_id)
/
ALTER TABLE private_conversation_deletions ADD CONSTRAINT schedule_deletion_parent_key UNIQUE NONCLUSTERED(conversation_id, deletion_event_id)
/
CREATE TABLE scheduled_conversation_refs (
    conversation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(conversation_id)<=72),
    creation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(creation_event_id)<=72),
    live_conversation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(live_conversation_id)<=72),
    deletion_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(deletion_event_id)<=72),
    FOREIGN KEY(creation_event_id) REFERENCES events(id),
    FOREIGN KEY(live_conversation_id) REFERENCES conversation_agent_sessions(conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_conversation_id IS NOT NULL AND live_conversation_id = conversation_id AND deletion_event_id IS NULL)
        OR (live_conversation_id IS NULL AND deletion_event_id IS NOT NULL))
)
/
CREATE TABLE scheduled_turn_refs (
    turn_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    conversation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(conversation_id)<=72),
    accepted_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(accepted_event_id)<=72),
    live_turn_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(live_turn_id)<=72),
    deletion_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(deletion_event_id)<=72),
    CONSTRAINT scheduled_turn_refs_uq_1 UNIQUE NONCLUSTERED(turn_id, conversation_id),
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id),
    FOREIGN KEY(accepted_event_id) REFERENCES events(id),
    FOREIGN KEY(live_turn_id, conversation_id) REFERENCES conversation_agent_turns(turn_id, conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_turn_id IS NOT NULL AND live_turn_id = turn_id AND deletion_event_id IS NULL)
        OR (live_turn_id IS NULL AND deletion_event_id IS NOT NULL))
)
/
ALTER TABLE scheduled_tasks ADD CONSTRAINT scheduled_conversation_fk
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id)
/
ALTER TABLE scheduled_occurrences ADD CONSTRAINT occurrence_conversation_fk
    FOREIGN KEY(session_id) REFERENCES scheduled_conversation_refs(conversation_id)
/
ALTER TABLE scheduled_occurrences ADD CONSTRAINT occurrence_turn_parent_fk
    FOREIGN KEY(turn_id, session_id) REFERENCES scheduled_turn_refs(turn_id, conversation_id)
/
