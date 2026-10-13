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
    profile_id VARCHAR(39) PRIMARY KEY,
    revision VARCHAR(36) NOT NULL,
    status VARCHAR(7) NOT NULL CHECK (status IN ('active','deleted')),
    record_json LONGTEXT NOT NULL CHECK (JSON_VALID(record_json)=1),
    CHECK (((CASE (JSON_TYPE(JSON_EXTRACT(record_json, '$.profile_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(record_json, '$.profile_id')) COLLATE utf8mb4_0900_bin)) END)='string')
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(record_json, '$.profile_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(record_json, '$.profile_id')) COLLATE utf8mb4_0900_bin) END)<=39 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(record_json, '$.profile_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(record_json, '$.profile_id')) COLLATE utf8mb4_0900_bin) END END)=profile_id),
    CHECK (((CASE (JSON_TYPE(JSON_EXTRACT(record_json, '$.revision')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(record_json, '$.revision')) COLLATE utf8mb4_0900_bin)) END)='string')
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(record_json, '$.revision')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(record_json, '$.revision')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(record_json, '$.revision')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(record_json, '$.revision')) COLLATE utf8mb4_0900_bin) END END)=revision),
    CHECK (((CASE (JSON_TYPE(JSON_EXTRACT(record_json, '$.status')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(record_json, '$.status')) COLLATE utf8mb4_0900_bin)) END)='string')
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(record_json, '$.status')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(record_json, '$.status')) COLLATE utf8mb4_0900_bin) END)<=7 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(record_json, '$.status')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(record_json, '$.status')) COLLATE utf8mb4_0900_bin) END END)=status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
