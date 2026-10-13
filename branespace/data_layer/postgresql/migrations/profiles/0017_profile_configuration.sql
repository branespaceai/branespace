-- Saved Profile configuration only. These projections confer no execution authority.
CREATE TABLE model_embedding_target_presets (
    preset_id TEXT COLLATE "C" PRIMARY KEY CHECK (preset_id ~ '^embed_preset_[0-9a-f]{32}$'),
    display_name TEXT NOT NULL CHECK (octet_length(display_name) BETWEEN 1 AND 128 AND display_name=btrim(display_name)),
    embedding_provider_id TEXT NOT NULL CHECK (octet_length(embedding_provider_id) BETWEEN 1 AND 255),
    embedding_provider_plugin_id TEXT NOT NULL CHECK (octet_length(embedding_provider_plugin_id) BETWEEN 1 AND 255),
    embedding_model_id TEXT NOT NULL CHECK (octet_length(embedding_model_id) BETWEEN 1 AND 255),
    revision TEXT COLLATE "C" NOT NULL UNIQUE CHECK (revision ~ '^rev_[0-9a-f]{32}$'),
    status TEXT NOT NULL CHECK (status IN ('active','deleted')),
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT,
    CHECK (updated_at >= created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR (status='deleted' AND deleted_at IS NOT NULL AND deleted_at>=created_at))
);
CREATE INDEX embedding_presets_status_updated ON model_embedding_target_presets(status,updated_at,preset_id);
CREATE TABLE model_embedding_target_preset_default (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    preset_id TEXT COLLATE "C" NOT NULL REFERENCES model_embedding_target_presets(preset_id),
    preset_revision TEXT COLLATE "C" NOT NULL CHECK (preset_revision ~ '^rev_[0-9a-f]{32}$'),
    set_at TEXT NOT NULL
);
CREATE TABLE agent_run_sequential_composition_presets (
    preset_id TEXT COLLATE "C" PRIMARY KEY CHECK (preset_id ~ '^preset_[0-9a-f]{32}$'),
    family TEXT COLLATE "C" NOT NULL CHECK (family IN (
        'agent.run.composition_preset.sequential_trusted_host.v1',
        'agent.run.composition_preset.sequential_trusted_host.v2',
        'agent.run.composition_preset.sequential_trusted_host.v3',
        'agent.run.composition_preset.sequential_trusted_host.v4',
        'agent.run.composition_preset.sequential_trusted_host.v5',
        'agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
    )),
    display_name TEXT NOT NULL CHECK (octet_length(display_name) BETWEEN 1 AND 128 AND display_name=btrim(display_name)),
    agent_provider_id TEXT NOT NULL CHECK (octet_length(agent_provider_id) BETWEEN 1 AND 255),
    agent_provider_plugin_id TEXT NOT NULL CHECK (octet_length(agent_provider_plugin_id) BETWEEN 1 AND 255),
    model_provider_id TEXT NOT NULL CHECK (octet_length(model_provider_id) BETWEEN 1 AND 255),
    model_provider_plugin_id TEXT NOT NULL CHECK (octet_length(model_provider_plugin_id) BETWEEN 1 AND 255),
    model_id TEXT NOT NULL CHECK (octet_length(model_id) BETWEEN 1 AND 255),
    memory_mode TEXT NOT NULL CHECK (memory_mode IN ('disabled','bound')),
    memory_plugin_id TEXT, memory_recall_provider_id TEXT, memory_observe_provider_id TEXT, memory_scope_id TEXT,
    computer_resource_reference TEXT, computer_selection_id TEXT,
    image_generation_provider_id TEXT, image_generation_provider_plugin_id TEXT, image_generation_model_id TEXT,
    web_search_provider_id TEXT, web_search_provider_plugin_id TEXT, web_search_model_id TEXT,
    function_tool_binding_set_digest TEXT CHECK (function_tool_binding_set_digest ~ '^sha256:[0-9a-f]{64}$'),
    function_tool_execution_profile TEXT CHECK (function_tool_execution_profile IS NULL OR (
        family='agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
        AND function_tool_execution_profile IN (
            'agent.run.sequential.conversation_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4'
        )
    )),
    revision TEXT COLLATE "C" NOT NULL UNIQUE CHECK (revision ~ '^rev_[0-9a-f]{32}$'),
    status TEXT NOT NULL CHECK (status IN ('active','deleted')),
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT,
    UNIQUE(preset_id,revision,family),
    CHECK (updated_at>=created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR (status='deleted' AND deleted_at IS NOT NULL AND deleted_at>=created_at)),
    CHECK ((memory_mode='disabled' AND memory_plugin_id IS NULL AND memory_recall_provider_id IS NULL AND memory_observe_provider_id IS NULL AND memory_scope_id IS NULL)
        OR (memory_mode='bound' AND memory_plugin_id IS NOT NULL AND memory_recall_provider_id IS NOT NULL AND memory_observe_provider_id IS NOT NULL AND memory_scope_id IS NOT NULL)),
    CHECK ((family IN ('agent.run.composition_preset.sequential_trusted_host.v5','agent.run.composition_preset.sequential_function_tools_trusted_host.v1') AND computer_resource_reference IS NULL AND computer_selection_id IS NOT NULL AND computer_selection_id ~ '^sha256:[0-9a-f]{64}$')
        OR (family NOT IN ('agent.run.composition_preset.sequential_trusted_host.v5','agent.run.composition_preset.sequential_function_tools_trusted_host.v1') AND computer_resource_reference IS NOT NULL AND computer_selection_id IS NULL)),
    CHECK ((image_generation_provider_id IS NULL AND image_generation_provider_plugin_id IS NULL AND image_generation_model_id IS NULL)
        OR (image_generation_provider_id IS NOT NULL AND image_generation_provider_plugin_id IS NOT NULL AND image_generation_model_id IS NOT NULL)),
    CHECK ((web_search_provider_id IS NULL AND web_search_provider_plugin_id IS NULL AND web_search_model_id IS NULL)
        OR (web_search_provider_id IS NOT NULL AND web_search_provider_plugin_id IS NOT NULL AND web_search_model_id IS NOT NULL)),
    CHECK (family!='agent.run.composition_preset.sequential_trusted_host.v1' OR (image_generation_provider_id IS NULL AND web_search_provider_id IS NULL)),
    CHECK ((family='agent.run.composition_preset.sequential_function_tools_trusted_host.v1' AND function_tool_binding_set_digest IS NOT NULL)
        OR (family!='agent.run.composition_preset.sequential_function_tools_trusted_host.v1' AND function_tool_binding_set_digest IS NULL AND function_tool_execution_profile IS NULL))
);
CREATE INDEX sequential_presets_status_updated ON agent_run_sequential_composition_presets(status,updated_at,preset_id);
CREATE TABLE agent_run_sequential_composition_preset_default (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    preset_id TEXT COLLATE "C" NOT NULL REFERENCES agent_run_sequential_composition_presets(preset_id),
    preset_revision TEXT COLLATE "C" NOT NULL CHECK (preset_revision ~ '^rev_[0-9a-f]{32}$'),
    set_at TEXT NOT NULL
);
CREATE TABLE agent_run_function_tool_preset_bindings (
    preset_id TEXT COLLATE "C" NOT NULL, preset_revision TEXT COLLATE "C" NOT NULL,
    preset_family TEXT COLLATE "C" NOT NULL CHECK (preset_family='agent.run.composition_preset.sequential_function_tools_trusted_host.v1'),
    ordinal INTEGER NOT NULL CHECK (ordinal BETWEEN 1 AND 32),
    binding_id TEXT COLLATE "C" NOT NULL CHECK (length(binding_id)=36),
    source_class TEXT NOT NULL CHECK (source_class IN ('typed_capability','remote_mcp')),
    binding_digest TEXT NOT NULL CHECK (binding_digest ~ '^sha256:[0-9a-f]{64}$'),
    binding_json TEXT NOT NULL CHECK (octet_length(binding_json) BETWEEN 2 AND 65536 AND jsonb_typeof(binding_json::jsonb)='object'),
    PRIMARY KEY(preset_id,preset_revision,ordinal), UNIQUE(preset_id,preset_revision,binding_id),
    FOREIGN KEY(preset_id,preset_revision,preset_family) REFERENCES agent_run_sequential_composition_presets(preset_id,revision,family) ON UPDATE CASCADE ON DELETE CASCADE
);
CREATE INDEX profile_event_identity ON events(((payload_json::jsonb->>'preset_id') COLLATE "C"), sequence DESC)
WHERE event_type IN ('kernel.model.embedding_target_preset.created','kernel.model.embedding_target_preset.replaced','kernel.model.embedding_target_preset.deleted',
'kernel.agent_run.sequential_composition_preset.created','kernel.agent_run.sequential_composition_preset.replaced','kernel.agent_run.sequential_composition_preset.deleted');
CREATE INDEX profile_default_event_head ON events(event_type,sequence DESC)
WHERE event_type IN ('kernel.model.embedding_target_preset.default_set','kernel.model.embedding_target_preset.default_cleared',
'kernel.agent_run.sequential_composition_preset.default_set','kernel.agent_run.sequential_composition_preset.default_cleared');

-- Read-only configuration prerequisites. No computer execution writer is admitted.

CREATE TABLE computer_supervised_challenges (
    schema_id TEXT COLLATE "C" NOT NULL,
    challenge_id TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    profile_id TEXT COLLATE "C" NOT NULL,
    state TEXT COLLATE "C" NOT NULL CHECK (state IN ('prepared','approved','consumed','expired','invalidated')),
    actor_id TEXT COLLATE "C" NOT NULL,
    command_name TEXT COLLATE "C" NOT NULL,
    command_origin TEXT COLLATE "C" NOT NULL,
    authority_scope TEXT COLLATE "C" NOT NULL,
    presenter_id TEXT COLLATE "C" NOT NULL,
    approval_method TEXT COLLATE "C" NOT NULL,
    host_generation_id TEXT COLLATE "C" NOT NULL,
    resource_reference TEXT COLLATE "C" NOT NULL,
    physical_resource_lock_id TEXT COLLATE "C" NOT NULL CHECK (physical_resource_lock_id ~ '^sha256:[0-9a-f]{64}$'),
    binding_digest TEXT COLLATE "C" NOT NULL,
    policy_digest TEXT COLLATE "C" NOT NULL,
    limits_digest TEXT COLLATE "C" NOT NULL,
    plan_commitment TEXT COLLATE "C" NOT NULL,
    fingerprint TEXT COLLATE "C" NOT NULL,
    request_schema_id TEXT COLLATE "C" NOT NULL,
    warning_id TEXT COLLATE "C" NOT NULL,
    issued_at TEXT COLLATE "C" NOT NULL,
    expires_at TEXT COLLATE "C" NOT NULL,
    state_changed_at TEXT COLLATE "C" NOT NULL,
    approved_at TEXT COLLATE "C",
    consumed_at TEXT COLLATE "C",
    authority_id TEXT COLLATE "C",
    operation_id TEXT COLLATE "C",
    invalidation_code TEXT COLLATE "C"
);

CREATE TABLE computer_supervised_authorities (
    schema_id TEXT COLLATE "C" NOT NULL,
    authority_id TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    authority_form TEXT COLLATE "C" NOT NULL,
    actor_id TEXT COLLATE "C" NOT NULL,
    command_origin TEXT COLLATE "C" NOT NULL,
    authority_scope TEXT COLLATE "C" NOT NULL,
    presenter_id TEXT COLLATE "C" NOT NULL,
    approval_method TEXT COLLATE "C" NOT NULL,
    challenge_id TEXT COLLATE "C" NOT NULL,
    operation_id TEXT COLLATE "C" NOT NULL,
    host_generation_id TEXT COLLATE "C" NOT NULL,
    binding_digest TEXT COLLATE "C" NOT NULL,
    policy_digest TEXT COLLATE "C" NOT NULL,
    limits_digest TEXT COLLATE "C" NOT NULL,
    plan_commitment TEXT COLLATE "C" NOT NULL,
    approved_at TEXT COLLATE "C" NOT NULL,
    consumed_at TEXT COLLATE "C" NOT NULL,
    expires_at TEXT COLLATE "C" NOT NULL,
    authority_digest TEXT COLLATE "C" NOT NULL
);

CREATE TABLE computer_execution_operations (
    schema_id TEXT COLLATE "C" NOT NULL,
    operation_id TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    profile_id TEXT COLLATE "C" NOT NULL,
    state TEXT COLLATE "C" NOT NULL CHECK (state IN ('intent_recorded','terminal_recorded')),
    actor_id TEXT COLLATE "C" NOT NULL,
    command_name TEXT COLLATE "C" NOT NULL,
    command_origin TEXT COLLATE "C" NOT NULL,
    authority_scope TEXT COLLATE "C" NOT NULL,
    challenge_id TEXT COLLATE "C" NOT NULL,
    authority_id TEXT COLLATE "C" NOT NULL,
    authority_digest TEXT COLLATE "C" NOT NULL,
    binding_digest TEXT COLLATE "C" NOT NULL,
    policy_digest TEXT COLLATE "C" NOT NULL,
    limits_digest TEXT COLLATE "C" NOT NULL,
    plan_commitment TEXT COLLATE "C" NOT NULL,
    physical_resource_lock_id TEXT COLLATE "C" NOT NULL CHECK (physical_resource_lock_id ~ '^sha256:[0-9a-f]{64}$'),
    request_schema_id TEXT COLLATE "C" NOT NULL,
    warning_id TEXT COLLATE "C" NOT NULL,
    http_idempotency_request_digest TEXT COLLATE "C",
    intent_event_id TEXT COLLATE "C" NOT NULL,
    terminal_event_id TEXT COLLATE "C",
    provider_outcome TEXT COLLATE "C",
    created_at TEXT COLLATE "C" NOT NULL,
    updated_at TEXT COLLATE "C" NOT NULL
);

CREATE TABLE agent_run_sequential_computer_operations (
    schema_id TEXT COLLATE "C" NOT NULL,
    schema_version BIGINT NOT NULL CHECK (schema_version = 1),
    operation_id TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    invocation_id TEXT COLLATE "C" NOT NULL,
    job_id TEXT COLLATE "C" NOT NULL,
    run_id TEXT COLLATE "C" NOT NULL,
    move_id TEXT COLLATE "C" NOT NULL,
    move_sequence BIGINT NOT NULL CHECK (move_sequence > 0),
    delegation_id TEXT COLLATE "C" NOT NULL,
    delegation_scope_digest TEXT COLLATE "C" NOT NULL,
    allowance_ordinal BIGINT NOT NULL CHECK (allowance_ordinal > 0),
    physical_resource_lock_id TEXT COLLATE "C" NOT NULL CHECK (physical_resource_lock_id ~ '^sha256:[0-9a-f]{64}$'),
    binding_digest TEXT COLLATE "C" NOT NULL,
    policy_digest TEXT COLLATE "C" NOT NULL,
    limits_digest TEXT COLLATE "C" NOT NULL,
    plan_commitment TEXT COLLATE "C" NOT NULL,
    operation_request_commitment TEXT COLLATE "C" NOT NULL,
    state TEXT COLLATE "C" NOT NULL CHECK (state IN ('intent_recorded','terminal_recorded')),
    intent_event_id TEXT COLLATE "C" NOT NULL,
    terminal_event_id TEXT COLLATE "C",
    provider_outcome TEXT COLLATE "C",
    created_at TEXT COLLATE "C" NOT NULL,
    updated_at TEXT COLLATE "C" NOT NULL
);

CREATE TABLE computer_execution_physical_resource_reservations (
    physical_resource_lock_id TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    operation_schema_id TEXT COLLATE "C" NOT NULL,
    operation_id TEXT COLLATE "C" NOT NULL,
    reserved_at TEXT COLLATE "C" NOT NULL
);

-- These native read indexes cover the existing exact canonical evidence selectors.
CREATE INDEX computer_quarantine_intents ON events(event_type, sequence);
CREATE INDEX computer_quarantine_operation_event ON events(((payload_json::jsonb->>'operation_id') COLLATE "C"), event_type, sequence);
CREATE INDEX computer_quarantine_job_event ON events(((payload_json::jsonb->>'job_id') COLLATE "C"), event_type, sequence);
CREATE INDEX computer_quarantine_direct_state ON computer_execution_operations(state,created_at,operation_id);
CREATE INDEX computer_quarantine_run_state ON agent_run_sequential_computer_operations(state,created_at,operation_id);
