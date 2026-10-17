-- Saved model-only Agent and embedding target profiles. No execution authority.
CREATE TABLE agent_run_model_only_composition_presets (
    preset_id VARCHAR2(39 BYTE) PRIMARY KEY CHECK (REGEXP_LIKE(preset_id, '^preset_[0-9a-f]{32}$', 'c')),
    display_name VARCHAR2(128 BYTE) NOT NULL CHECK (display_name=TRIM(display_name)),
    agent_provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (agent_provider_id=TRIM(agent_provider_id)),
    agent_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL CHECK (agent_provider_plugin_id=TRIM(agent_provider_plugin_id)),
    model_provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (model_provider_id=TRIM(model_provider_id)),
    model_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL CHECK (model_provider_plugin_id=TRIM(model_provider_plugin_id)),
    model_id VARCHAR2(255 BYTE) NOT NULL CHECK (model_id=TRIM(model_id)),
    revision VARCHAR2(36 BYTE) NOT NULL UNIQUE CHECK (REGEXP_LIKE(revision, '^rev_[0-9a-f]{32}$', 'c')),
    status VARCHAR2(7 BYTE) NOT NULL CHECK (status IN ('active','deleted')),
    created_at VARCHAR2(24 BYTE) NOT NULL,
    updated_at VARCHAR2(24 BYTE) NOT NULL,
    deleted_at VARCHAR2(24 BYTE),
    CHECK (updated_at >= created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR
        (status='deleted' AND deleted_at IS NOT NULL AND deleted_at>=created_at))
)
/
CREATE INDEX model_only_presets_status_updated_idx
    ON agent_run_model_only_composition_presets(status,updated_at,preset_id)
/
CREATE TABLE agent_run_model_only_composition_preset_default (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    preset_id VARCHAR2(39 BYTE) NOT NULL REFERENCES agent_run_model_only_composition_presets(preset_id),
    preset_revision VARCHAR2(36 BYTE) NOT NULL CHECK (REGEXP_LIKE(preset_revision, '^rev_[0-9a-f]{32}$', 'c')),
    set_at VARCHAR2(24 BYTE) NOT NULL
)
/
CREATE TABLE model_embedding_target_presets (
    preset_id VARCHAR2(45 BYTE) PRIMARY KEY CHECK (REGEXP_LIKE(preset_id, '^embed_preset_[0-9a-f]{32}$', 'c')),
    display_name VARCHAR2(128 BYTE) NOT NULL CHECK (display_name=TRIM(display_name)),
    embedding_provider_id VARCHAR2(255 BYTE) NOT NULL,
    embedding_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL,
    embedding_model_id VARCHAR2(255 BYTE) NOT NULL,
    revision VARCHAR2(36 BYTE) NOT NULL UNIQUE CHECK (REGEXP_LIKE(revision, '^rev_[0-9a-f]{32}$', 'c')),
    status VARCHAR2(7 BYTE) NOT NULL CHECK (status IN ('active','deleted')),
    created_at VARCHAR2(24 BYTE) NOT NULL,
    updated_at VARCHAR2(24 BYTE) NOT NULL,
    deleted_at VARCHAR2(24 BYTE),
    CHECK (updated_at >= created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR
        (status='deleted' AND deleted_at IS NOT NULL AND deleted_at>=created_at))
)
/
CREATE INDEX embedding_presets_status_updated
    ON model_embedding_target_presets(status,updated_at,preset_id)
/
CREATE TABLE model_embedding_target_preset_default (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    preset_id VARCHAR2(45 BYTE) NOT NULL REFERENCES model_embedding_target_presets(preset_id),
    preset_revision VARCHAR2(36 BYTE) NOT NULL CHECK (REGEXP_LIKE(preset_revision, '^rev_[0-9a-f]{32}$', 'c')),
    set_at VARCHAR2(24 BYTE) NOT NULL
)
/

-- Sequential and function-tool Agent profiles with revision-bound children.
CREATE TABLE agent_run_sequential_composition_presets (
    preset_id VARCHAR2(39 BYTE) PRIMARY KEY CHECK (REGEXP_LIKE(preset_id, '^preset_[0-9a-f]{32}$', 'c')),
    family VARCHAR2(80 BYTE) NOT NULL CHECK (family IN (
        'agent.run.composition_preset.sequential_trusted_host.v1',
        'agent.run.composition_preset.sequential_trusted_host.v2',
        'agent.run.composition_preset.sequential_trusted_host.v3',
        'agent.run.composition_preset.sequential_trusted_host.v4',
        'agent.run.composition_preset.sequential_trusted_host.v5',
        'agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
    )),
    display_name VARCHAR2(128 BYTE) NOT NULL CHECK (LENGTHB(display_name) BETWEEN 1 AND 128 AND display_name=TRIM(display_name)),
    agent_provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(agent_provider_id) BETWEEN 1 AND 255),
    agent_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(agent_provider_plugin_id) BETWEEN 1 AND 255),
    model_provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(model_provider_id) BETWEEN 1 AND 255),
    model_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(model_provider_plugin_id) BETWEEN 1 AND 255),
    model_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(model_id) BETWEEN 1 AND 255),
    memory_mode VARCHAR2(8 BYTE) NOT NULL CHECK (memory_mode IN ('disabled','bound')),
    memory_plugin_id VARCHAR2(255 BYTE), memory_recall_provider_id VARCHAR2(255 BYTE), memory_observe_provider_id VARCHAR2(255 BYTE), memory_scope_id VARCHAR2(255 BYTE),
    computer_resource_reference VARCHAR2(36 BYTE), computer_selection_id VARCHAR2(71 BYTE),
    image_generation_provider_id VARCHAR2(255 BYTE), image_generation_provider_plugin_id VARCHAR2(255 BYTE), image_generation_model_id VARCHAR2(255 BYTE),
    web_search_provider_id VARCHAR2(255 BYTE), web_search_provider_plugin_id VARCHAR2(255 BYTE), web_search_model_id VARCHAR2(255 BYTE),
    function_tool_binding_set_digest VARCHAR2(71 BYTE) CHECK (REGEXP_LIKE(function_tool_binding_set_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    function_tool_execution_profile VARCHAR2(100 BYTE),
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
    revision VARCHAR2(36 BYTE) NOT NULL UNIQUE CHECK (REGEXP_LIKE(revision, '^rev_[0-9a-f]{32}$', 'c')),
    status VARCHAR2(7 BYTE) NOT NULL CHECK (status IN ('active','deleted')),
    created_at VARCHAR2(24 BYTE) NOT NULL, updated_at VARCHAR2(24 BYTE) NOT NULL, deleted_at VARCHAR2(24 BYTE),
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
)
/
CREATE INDEX sequential_presets_status_updated ON agent_run_sequential_composition_presets(status,updated_at,preset_id)
/
CREATE TABLE agent_run_sequential_composition_preset_default (
    singleton NUMBER(3) PRIMARY KEY CHECK (singleton=1),
    preset_id VARCHAR2(39 BYTE) NOT NULL REFERENCES agent_run_sequential_composition_presets(preset_id),
    preset_revision VARCHAR2(36 BYTE) NOT NULL CHECK (REGEXP_LIKE(preset_revision, '^rev_[0-9a-f]{32}$', 'c')),
    set_at VARCHAR2(24 BYTE) NOT NULL
)
/
CREATE TABLE agent_run_function_tool_preset_bindings (
    preset_id VARCHAR2(39 BYTE) NOT NULL, preset_revision VARCHAR2(36 BYTE) NOT NULL,
    preset_family VARCHAR2(80 BYTE) NOT NULL CHECK (preset_family='agent.run.composition_preset.sequential_function_tools_trusted_host.v1'),
    ordinal NUMBER(3) NOT NULL CHECK (ordinal BETWEEN 1 AND 32),
    binding_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(binding_id)=36),
    source_class VARCHAR2(16 BYTE) NOT NULL CHECK (source_class IN ('typed_capability','remote_mcp')),
    binding_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(binding_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    binding_json CLOB NOT NULL CHECK (binding_json IS JSON STRICT),
    PRIMARY KEY(preset_id,preset_revision,ordinal), UNIQUE(preset_id,preset_revision,binding_id),
    FOREIGN KEY(preset_id,preset_revision,preset_family) REFERENCES agent_run_sequential_composition_presets(preset_id,revision,family) ON DELETE CASCADE
)
/
CREATE TABLE routing_profiles (
    profile_id VARCHAR2(39 BYTE) PRIMARY KEY,
    revision VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    status VARCHAR2(7 BYTE) NOT NULL CHECK (status IN ('active','deleted')),
    created_at VARCHAR2(24 BYTE) NOT NULL,
    updated_at VARCHAR2(24 BYTE) NOT NULL,
    deleted_at VARCHAR2(24 BYTE),
    display_name VARCHAR2(128 BYTE) NOT NULL CHECK (LENGTHB(display_name) BETWEEN 1 AND 128),
    router_provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(router_provider_id) BETWEEN 1 AND 255),
    router_plugin_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(router_plugin_id) BETWEEN 1 AND 255),
    router_manifest_digest VARCHAR2(71 BYTE) NOT NULL CHECK (LENGTHB(router_manifest_digest) BETWEEN 1 AND 71),
    router_runtime_artifact_revision VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(router_runtime_artifact_revision) BETWEEN 1 AND 255),
    router_settings_revision VARCHAR2(255 BYTE) CHECK (LENGTHB(router_settings_revision) BETWEEN 1 AND 255),
    source_event_id VARCHAR2(512 BYTE) NOT NULL UNIQUE,
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (updated_at>=created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR (status='deleted' AND deleted_at IS NOT NULL AND deleted_at=updated_at))
)
/
