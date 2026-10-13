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
    revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    status nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active','deleted')),
    record_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(record_json,VALUE)=1),
    CHECK (((CASE ((CASE [__core__].core_json_type(record_json,N'$',N'profile_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(record_json,N'$',N'profile_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string')
        AND (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(record_json,N'$',N'profile_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(record_json,N'$',N'profile_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=39 THEN CASE WHEN ((CASE [__core__].core_json_type(record_json,N'$',N'profile_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(record_json,N'$',N'profile_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)=profile_id),
    CHECK (((CASE ((CASE [__core__].core_json_type(record_json,N'$',N'revision') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(record_json,N'$',N'revision') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string')
        AND (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(record_json,N'$',N'revision') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(record_json,N'$',N'revision',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(record_json,N'$',N'revision') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(record_json,N'$',N'revision',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)=revision),
    CHECK (((CASE ((CASE [__core__].core_json_type(record_json,N'$',N'status') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(record_json,N'$',N'status') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string')
        AND (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(record_json,N'$',N'status') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(record_json,N'$',N'status',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=7 THEN CASE WHEN ((CASE [__core__].core_json_type(record_json,N'$',N'status') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(record_json,N'$',N'status',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)=status)
)
/
