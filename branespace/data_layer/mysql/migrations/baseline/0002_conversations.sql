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
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE agent_run_model_only_composition_presets (
    preset_id VARCHAR(39) PRIMARY KEY CHECK (REGEXP_LIKE(preset_id, '^preset_[0-9a-f]{32}$', 'c')),
    display_name VARCHAR(128) NOT NULL CHECK (display_name=TRIM(display_name)),
    agent_provider_id VARCHAR(255) NOT NULL CHECK (agent_provider_id=TRIM(agent_provider_id)),
    agent_provider_plugin_id VARCHAR(255) NOT NULL CHECK (agent_provider_plugin_id=TRIM(agent_provider_plugin_id)),
    model_provider_id VARCHAR(255) NOT NULL CHECK (model_provider_id=TRIM(model_provider_id)),
    model_provider_plugin_id VARCHAR(255) NOT NULL CHECK (model_provider_plugin_id=TRIM(model_provider_plugin_id)),
    model_id VARCHAR(255) NOT NULL CHECK (model_id=TRIM(model_id)),
    revision VARCHAR(36) NOT NULL UNIQUE CHECK (REGEXP_LIKE(revision, '^rev_[0-9a-f]{32}$', 'c')),
    status VARCHAR(7) NOT NULL CHECK (status IN ('active','deleted')),
    created_at VARCHAR(24) NOT NULL,
    updated_at VARCHAR(24) NOT NULL,
    deleted_at VARCHAR(24),
    CHECK (updated_at >= created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR
        (status='deleted' AND deleted_at IS NOT NULL AND deleted_at>=created_at))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX model_only_presets_status_updated_idx
    ON agent_run_model_only_composition_presets(status,updated_at,preset_id)
/
CREATE TABLE agent_run_model_only_composition_preset_default (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    preset_id VARCHAR(39) NOT NULL,
    preset_revision VARCHAR(36) NOT NULL CHECK (REGEXP_LIKE(preset_revision, '^rev_[0-9a-f]{32}$', 'c')),
    set_at VARCHAR(24) NOT NULL,
    FOREIGN KEY (preset_id) REFERENCES agent_run_model_only_composition_presets(preset_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE model_embedding_target_presets (
    preset_id VARCHAR(45) PRIMARY KEY CHECK (REGEXP_LIKE(preset_id, '^embed_preset_[0-9a-f]{32}$', 'c')),
    display_name VARCHAR(128) NOT NULL CHECK (display_name=TRIM(display_name)),
    embedding_provider_id VARCHAR(255) NOT NULL,
    embedding_provider_plugin_id VARCHAR(255) NOT NULL,
    embedding_model_id VARCHAR(255) NOT NULL,
    revision VARCHAR(36) NOT NULL UNIQUE CHECK (REGEXP_LIKE(revision, '^rev_[0-9a-f]{32}$', 'c')),
    status VARCHAR(7) NOT NULL CHECK (status IN ('active','deleted')),
    created_at VARCHAR(24) NOT NULL,
    updated_at VARCHAR(24) NOT NULL,
    deleted_at VARCHAR(24),
    CHECK (updated_at >= created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR
        (status='deleted' AND deleted_at IS NOT NULL AND deleted_at>=created_at))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX embedding_presets_status_updated
    ON model_embedding_target_presets(status,updated_at,preset_id)
/
CREATE TABLE model_embedding_target_preset_default (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    preset_id VARCHAR(45) NOT NULL,
    preset_revision VARCHAR(36) NOT NULL CHECK (REGEXP_LIKE(preset_revision, '^rev_[0-9a-f]{32}$', 'c')),
    set_at VARCHAR(24) NOT NULL,
    FOREIGN KEY (preset_id) REFERENCES model_embedding_target_presets(preset_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE agent_run_sequential_composition_presets (
    preset_id VARCHAR(39) PRIMARY KEY CHECK (REGEXP_LIKE(preset_id, '^preset_[0-9a-f]{32}$', 'c')),
    family VARCHAR(80) NOT NULL CHECK (family IN (
        'agent.run.composition_preset.sequential_trusted_host.v1',
        'agent.run.composition_preset.sequential_trusted_host.v2',
        'agent.run.composition_preset.sequential_trusted_host.v3',
        'agent.run.composition_preset.sequential_trusted_host.v4',
        'agent.run.composition_preset.sequential_trusted_host.v5',
        'agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
    )),
    display_name VARCHAR(128) NOT NULL CHECK (OCTET_LENGTH(display_name) BETWEEN 1 AND 128 AND display_name=TRIM(display_name)),
    agent_provider_id VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(agent_provider_id) BETWEEN 1 AND 255),
    agent_provider_plugin_id VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(agent_provider_plugin_id) BETWEEN 1 AND 255),
    model_provider_id VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(model_provider_id) BETWEEN 1 AND 255),
    model_provider_plugin_id VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(model_provider_plugin_id) BETWEEN 1 AND 255),
    model_id VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(model_id) BETWEEN 1 AND 255),
    memory_mode VARCHAR(8) NOT NULL CHECK (memory_mode IN ('disabled','bound')),
    memory_plugin_id VARCHAR(255),
    memory_recall_provider_id VARCHAR(255),
    memory_observe_provider_id VARCHAR(255),
    memory_scope_id VARCHAR(255),
    computer_resource_reference VARCHAR(36),
    computer_selection_id VARCHAR(71),
    image_generation_provider_id VARCHAR(255),
    image_generation_provider_plugin_id VARCHAR(255),
    image_generation_model_id VARCHAR(255),
    web_search_provider_id VARCHAR(255),
    web_search_provider_plugin_id VARCHAR(255),
    web_search_model_id VARCHAR(255),
    function_tool_binding_set_digest VARCHAR(71) CHECK (REGEXP_LIKE(function_tool_binding_set_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    function_tool_execution_profile VARCHAR(100),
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
    revision VARCHAR(36) NOT NULL UNIQUE CHECK (REGEXP_LIKE(revision, '^rev_[0-9a-f]{32}$', 'c')),
    status VARCHAR(7) NOT NULL CHECK (status IN ('active','deleted')),
    created_at VARCHAR(24) NOT NULL,
    updated_at VARCHAR(24) NOT NULL,
    deleted_at VARCHAR(24),
    UNIQUE(preset_id,revision,family),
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX sequential_presets_status_updated ON agent_run_sequential_composition_presets (status,
    updated_at,
    preset_id)
/
CREATE TABLE agent_run_sequential_composition_preset_default (
    singleton BIGINT PRIMARY KEY CHECK (singleton=1),
    preset_id VARCHAR(39) NOT NULL,
    preset_revision VARCHAR(36) NOT NULL CHECK (REGEXP_LIKE(preset_revision, '^rev_[0-9a-f]{32}$', 'c')),
    set_at VARCHAR(24) NOT NULL,
    FOREIGN KEY (preset_id) REFERENCES agent_run_sequential_composition_presets(preset_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE agent_run_function_tool_preset_bindings (
    preset_id VARCHAR(39) NOT NULL,
    preset_revision VARCHAR(36) NOT NULL,
    preset_family VARCHAR(80) NOT NULL CHECK (preset_family='agent.run.composition_preset.sequential_function_tools_trusted_host.v1'),
    ordinal BIGINT NOT NULL CHECK (ordinal BETWEEN 1 AND 32),
    binding_id VARCHAR(36) NOT NULL CHECK (length(binding_id)=36),
    source_class VARCHAR(16) NOT NULL CHECK (source_class IN ('typed_capability','remote_mcp')),
    binding_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(binding_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    binding_json LONGTEXT NOT NULL CHECK (JSON_VALID(binding_json)=1),
    PRIMARY KEY(preset_id,preset_revision,ordinal),
    UNIQUE(preset_id,preset_revision,binding_id),
    FOREIGN KEY(preset_id,preset_revision,preset_family) REFERENCES agent_run_sequential_composition_presets(preset_id,revision,family) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE routing_profiles (
    profile_id varchar(39) COLLATE utf8mb4_0900_bin PRIMARY KEY,
    revision varchar(36) COLLATE utf8mb4_0900_bin NOT NULL UNIQUE,
    status varchar(7) COLLATE utf8mb4_0900_bin NOT NULL CHECK (status IN ('active','deleted')),
    created_at varchar(24) COLLATE utf8mb4_0900_bin NOT NULL,
    updated_at varchar(24) COLLATE utf8mb4_0900_bin NOT NULL,
    deleted_at varchar(24) COLLATE utf8mb4_0900_bin,
    display_name varchar(128) COLLATE utf8mb4_0900_bin NOT NULL CHECK (OCTET_LENGTH(display_name) BETWEEN 1 AND 128),
    router_provider_id varchar(255) COLLATE utf8mb4_0900_bin NOT NULL CHECK (OCTET_LENGTH(router_provider_id) BETWEEN 1 AND 255),
    router_plugin_id varchar(255) COLLATE utf8mb4_0900_bin NOT NULL CHECK (OCTET_LENGTH(router_plugin_id) BETWEEN 1 AND 255),
    router_manifest_digest varchar(71) COLLATE utf8mb4_0900_bin NOT NULL CHECK (OCTET_LENGTH(router_manifest_digest) BETWEEN 1 AND 71),
    router_runtime_artifact_revision varchar(255) COLLATE utf8mb4_0900_bin NOT NULL CHECK (OCTET_LENGTH(router_runtime_artifact_revision) BETWEEN 1 AND 255),
    router_settings_revision varchar(255) COLLATE utf8mb4_0900_bin CHECK (OCTET_LENGTH(router_settings_revision) BETWEEN 1 AND 255),
    source_event_id varchar(512) COLLATE utf8mb4_0900_bin NOT NULL UNIQUE,
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (updated_at>=created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR (status='deleted' AND deleted_at IS NOT NULL AND deleted_at=updated_at))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE local_managed_contexts (
    context_id VARCHAR(36) PRIMARY KEY,
    ownership_relation_id VARCHAR(36) NOT NULL UNIQUE,
    local_principal_id VARCHAR(36) NOT NULL,
    configuration_digest VARCHAR(64) NOT NULL CHECK (CHAR_LENGTH(configuration_digest)=64),
    configuration_json LONGTEXT NOT NULL CHECK (JSON_VALID(configuration_json)=1),
    remote_principal_id VARCHAR(36) NOT NULL,
    remote_private_space_id VARCHAR(36) NOT NULL,
    state VARCHAR(6) NOT NULL CHECK (state IN ('active','left')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    joined_event_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL,
    UNIQUE (local_principal_id,configuration_digest,remote_principal_id,remote_private_space_id),
    FOREIGN KEY (context_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (local_principal_id) REFERENCES branes(id),
    FOREIGN KEY (joined_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE local_node_bindings (
    binding_id VARCHAR(36) PRIMARY KEY,
    context_id VARCHAR(36) NOT NULL UNIQUE,
    local_principal_id VARCHAR(36) NOT NULL,
    credential_id VARCHAR(36) NOT NULL UNIQUE,
    revision BIGINT NOT NULL CHECK (revision>=1),
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    prepared_event_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL,
    FOREIGN KEY (binding_id) REFERENCES branes(id),
    FOREIGN KEY (context_id) REFERENCES local_managed_contexts(context_id),
    FOREIGN KEY (local_principal_id) REFERENCES branes(id),
    FOREIGN KEY (prepared_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE enrolled_nodes (
    node_id VARCHAR(36) PRIMARY KEY,
    ownership_relation_id VARCHAR(36) NOT NULL UNIQUE,
    store_id VARCHAR(36) NOT NULL,
    history_id VARCHAR(36) NOT NULL,
    context_id VARCHAR(255) NOT NULL,
    principal_id VARCHAR(36) NOT NULL,
    private_space_id VARCHAR(36) NOT NULL,
    credential_id VARCHAR(36) NOT NULL UNIQUE,
    verifier_digest VARCHAR(64) NOT NULL CHECK (CHAR_LENGTH(verifier_digest)=64),
    state VARCHAR(7) NOT NULL CHECK (state IN ('active','revoked')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    enrollment_event_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL,
    FOREIGN KEY (context_id,principal_id) REFERENCES managed_memberships(context_id,principal_id),
    FOREIGN KEY (node_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (enrollment_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE enrolled_node_credentials (
    credential_id VARCHAR(36) PRIMARY KEY,
    verifier_digest VARCHAR(64) NOT NULL UNIQUE CHECK (CHAR_LENGTH(verifier_digest)=64),
    node_id VARCHAR(36) NOT NULL,
    purpose VARCHAR(22) NOT NULL CHECK (purpose IN ('new_work','prior_attempt_evidence')),
    source_event_id VARCHAR(36) NOT NULL,
    FOREIGN KEY (node_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE prior_attempt_authorities (
    authority_id VARCHAR(36) PRIMARY KEY,
    node_relation_id VARCHAR(36) NOT NULL UNIQUE,
    node_id VARCHAR(36) NOT NULL,
    store_id VARCHAR(36) NOT NULL,
    history_id VARCHAR(36) NOT NULL,
    context_id VARCHAR(255) NOT NULL,
    principal_id VARCHAR(36) NOT NULL,
    private_space_id VARCHAR(36) NOT NULL,
    operation_id VARCHAR(36) NOT NULL,
    attempt_id VARCHAR(36) NOT NULL,
    origin_generation VARCHAR(36) NOT NULL,
    evidence_contract VARCHAR(255) NOT NULL,
    credential_id VARCHAR(36) NOT NULL UNIQUE,
    verifier_digest VARCHAR(64) NOT NULL CHECK (CHAR_LENGTH(verifier_digest)=64),
    intake_state VARCHAR(7) NOT NULL CHECK (intake_state IN ('active','revoked')),
    custody_state VARCHAR(10) NOT NULL CHECK (custody_state IN ('unresolved','settled','disposed')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    retained_event_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL,
    UNIQUE (store_id,history_id,node_id,operation_id,attempt_id),
    FOREIGN KEY (authority_id) REFERENCES branes(id),
    FOREIGN KEY (node_relation_id) REFERENCES relations(id),
    FOREIGN KEY (node_id) REFERENCES enrolled_nodes(node_id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (retained_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE origin_attempt_custody (
    custody_id VARCHAR(36) PRIMARY KEY,
    context_id VARCHAR(36) NOT NULL,
    local_principal_id VARCHAR(36) NOT NULL,
    store_id VARCHAR(36) NOT NULL,
    history_id VARCHAR(36) NOT NULL,
    node_id VARCHAR(36) NOT NULL,
    operation_id VARCHAR(36) NOT NULL,
    attempt_id VARCHAR(36) NOT NULL,
    custody_state VARCHAR(10) NOT NULL CHECK (custody_state IN ('unresolved','settled','disposed')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    prepared_event_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL,
    UNIQUE (store_id,history_id,node_id,operation_id,attempt_id),
    FOREIGN KEY (custody_id) REFERENCES branes(id),
    FOREIGN KEY (context_id) REFERENCES local_managed_contexts(context_id),
    FOREIGN KEY (local_principal_id) REFERENCES branes(id),
    FOREIGN KEY (prepared_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE conversation_pending_inputs (
    input_id VARCHAR(36) PRIMARY KEY,
    session_id VARCHAR(36) NOT NULL,
    `mode` VARCHAR(5) NOT NULL CHECK (`mode` IN ('queue','steer')),
    revision BIGINT NOT NULL CHECK (revision>0),
    state VARCHAR(11) NOT NULL CHECK (state IN ('pending','dispatching','running','applied','held','completed','removed')),
    position BIGINT NOT NULL CHECK (position>0),
    command_object_id VARCHAR(64) NOT NULL,
    request_digest VARCHAR(64) NOT NULL,
    target_turn_id VARCHAR(36),
    turn_id VARCHAR(36),
    reason LONGTEXT,
    latest_event_id VARCHAR(36) NOT NULL,
    FOREIGN KEY (input_id) REFERENCES branes(id),
    FOREIGN KEY (session_id) REFERENCES branes(id),
    FOREIGN KEY (target_turn_id) REFERENCES branes(id),
    FOREIGN KEY (turn_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX pending_input_session_idx ON conversation_pending_inputs (session_id)
/
CREATE TABLE managed_pending_input_origins (
    input_id VARCHAR(36) PRIMARY KEY,
    session_id VARCHAR(36) NOT NULL,
    store_id VARCHAR(36) NOT NULL,
    history_id VARCHAR(36) NOT NULL,
    context_id VARCHAR(255) NOT NULL,
    principal_id VARCHAR(36) NOT NULL,
    private_space_id VARCHAR(36) NOT NULL,
    node_id VARCHAR(36) NOT NULL,
    enrollment_event_id VARCHAR(36) NOT NULL,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    FOREIGN KEY (input_id) REFERENCES conversation_pending_inputs(input_id) ON DELETE CASCADE,
    FOREIGN KEY (session_id) REFERENCES branes(id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (node_id) REFERENCES enrolled_nodes(node_id),
    FOREIGN KEY (enrollment_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX managed_origin_session_idx ON managed_pending_input_origins (session_id)
/
CREATE TABLE conversation_input_controls (
    session_id VARCHAR(36) NOT NULL,
    history_id VARCHAR(36) NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>0),
    paused TINYINT NOT NULL CHECK (paused IN (0,1)),
    reviewed_turn_id VARCHAR(36),
    latest_event_id VARCHAR(36) NOT NULL UNIQUE,
    PRIMARY KEY (history_id,session_id),
    FOREIGN KEY (session_id) REFERENCES branes(id),
    FOREIGN KEY (reviewed_turn_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER input_control_history_guard_ins BEFORE INSERT ON conversation_input_controls FOR EACH ROW
BEGIN
DECLARE matching_facts BIGINT;

    IF FALSE AND NEW.history_id<>NEW.history_id THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20013,MESSAGE_TEXT='Queue control history is immutable';
    END IF;
    SELECT COUNT(*) INTO matching_facts FROM events e WHERE e.id=NEW.latest_event_id
        AND e.event_type='kernel.conversation_inputs.control.updated'
        AND e.source='kernel.conversation_inputs'
        AND ((CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.history_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.history_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.session_id AND (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.history_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.history_id);
    IF matching_facts<>1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20014,MESSAGE_TEXT='Queue control history requires its canonical event';
    END IF;
END
/
CREATE TRIGGER input_control_history_guard_upd BEFORE UPDATE ON conversation_input_controls FOR EACH ROW
BEGIN
DECLARE matching_facts BIGINT;

    IF TRUE AND NEW.history_id<>OLD.history_id THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20013,MESSAGE_TEXT='Queue control history is immutable';
    END IF;
    SELECT COUNT(*) INTO matching_facts FROM events e WHERE e.id=NEW.latest_event_id
        AND e.event_type='kernel.conversation_inputs.control.updated'
        AND e.source='kernel.conversation_inputs'
        AND ((CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.history_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.history_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.session_id AND (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.history_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.history_id);
    IF matching_facts<>1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20014,MESSAGE_TEXT='Queue control history requires its canonical event';
    END IF;
END
/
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
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE private_conversation_deletions (
    conversation_id VARCHAR(36) PRIMARY KEY,
    principal_id VARCHAR(36) NOT NULL,
    private_space_id VARCHAR(36) NOT NULL,
    conversation_event_id VARCHAR(36) NOT NULL,
    ownership_relation_id VARCHAR(36) NOT NULL,
    ownership_event_id VARCHAR(36) NOT NULL,
    deletion_event_id VARCHAR(36) NOT NULL UNIQUE,
    previous_revision BIGINT NOT NULL CHECK (previous_revision>0),
    command_origin VARCHAR(12) NOT NULL CHECK (command_origin IN ('local.cli','local.http','managed.http')),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (conversation_event_id) REFERENCES events(id),
    FOREIGN KEY (ownership_event_id) REFERENCES events(id),
    FOREIGN KEY (deletion_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX private_deletion_scope ON private_conversation_deletions (principal_id,
    private_space_id,
    conversation_id)
/
CREATE TABLE conversation_agent_session_content_deletions (
    session_id VARCHAR(36) NOT NULL,
    content_object_id VARCHAR(64) NOT NULL CHECK (REGEXP_LIKE(content_object_id,'^[0-9a-f]{64}$','c')),
    deletion_event_id VARCHAR(36) NOT NULL,
    created_at VARCHAR(64) NOT NULL,
    PRIMARY KEY (session_id,content_object_id),
    FOREIGN KEY (deletion_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX conversation_deletion_created ON conversation_agent_session_content_deletions (created_at,
    session_id,
    content_object_id)
/
-- Scheduling retains only content-free deleted target references.
ALTER TABLE conversation_agent_turns ADD CONSTRAINT schedule_turn_parent_key UNIQUE(turn_id, conversation_id)
/
ALTER TABLE private_conversation_deletions ADD CONSTRAINT schedule_deletion_parent_key UNIQUE(conversation_id, deletion_event_id)
/
CREATE TABLE scheduled_conversation_refs (
    conversation_id VARCHAR(36) PRIMARY KEY,
    creation_event_id VARCHAR(36) NOT NULL,
    live_conversation_id VARCHAR(36),
    deletion_event_id VARCHAR(36),
    FOREIGN KEY(creation_event_id) REFERENCES events(id),
    FOREIGN KEY(live_conversation_id) REFERENCES conversation_agent_sessions(conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_conversation_id IS NOT NULL AND live_conversation_id = conversation_id AND deletion_event_id IS NULL)
        OR (live_conversation_id IS NULL AND deletion_event_id IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE scheduled_turn_refs (
    turn_id VARCHAR(36) PRIMARY KEY,
    conversation_id VARCHAR(36) NOT NULL,
    accepted_event_id VARCHAR(36) NOT NULL,
    live_turn_id VARCHAR(36),
    deletion_event_id VARCHAR(36),
    UNIQUE(turn_id, conversation_id),
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id),
    FOREIGN KEY(accepted_event_id) REFERENCES events(id),
    FOREIGN KEY(live_turn_id, conversation_id) REFERENCES conversation_agent_turns(turn_id, conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_turn_id IS NOT NULL AND live_turn_id = turn_id AND deletion_event_id IS NULL)
        OR (live_turn_id IS NULL AND deletion_event_id IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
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
