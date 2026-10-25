CREATE TABLE local_identity_bindings (
    local_binding TEXT COLLATE "C" PRIMARY KEY NOT NULL CHECK (local_binding = 'local.node.operator'),
    principal_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES branes(id),
    private_space_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES branes(id),
    ownership_relation_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES relations(id),
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    CHECK (principal_id <> private_space_id)
);

CREATE INDEX conversation_turn_worker_state
    ON conversation_agent_turns(state, accepted_event_sequence)
    WHERE state IN ('queued', 'running', 'cancellation_requested');

CREATE TABLE plugin_registry_sources (
    source_id TEXT COLLATE "C" PRIMARY KEY CHECK (source_id ~ '^registry_source_[0-9a-f]{32}$'),
    kind TEXT NOT NULL CHECK (kind IN ('official', 'custom')),
    registry_id TEXT COLLATE "C" NOT NULL CHECK (
        octet_length(registry_id) BETWEEN 1 AND 255 AND registry_id = btrim(registry_id)
    ),
    display_name TEXT NOT NULL CHECK (
        octet_length(display_name) BETWEEN 1 AND 128 AND display_name = btrim(display_name)
    ),
    base_url TEXT COLLATE "C" NOT NULL CHECK (
        octet_length(base_url) BETWEEN 1 AND 2048 AND base_url = btrim(base_url)
        AND right(base_url, 1) <> '/'
    ),
    api_base_url TEXT COLLATE "C" NOT NULL CHECK (
        octet_length(api_base_url) BETWEEN 1 AND 2048 AND api_base_url = btrim(api_base_url)
        AND right(api_base_url, 1) <> '/'
    ),
    protocol_version TEXT NOT NULL CHECK (protocol_version = '1.0'),
    anonymous_access BOOLEAN NOT NULL CHECK (anonymous_access),
    enabled BOOLEAN NOT NULL,
    priority INTEGER NOT NULL CHECK (priority BETWEEN 0 AND 1000),
    allow_insecure_http BOOLEAN NOT NULL,
    identity_digest TEXT NOT NULL CHECK (identity_digest ~ '^sha256:[0-9a-f]{64}$'),
    revision TEXT COLLATE "C" NOT NULL UNIQUE CHECK (revision ~ '^rev_[0-9a-f]{32}$'),
    status TEXT NOT NULL CHECK (status IN ('active', 'deleted')),
    created_at TEXT COLLATE "C" NOT NULL CHECK (
        created_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
    ),
    updated_at TEXT COLLATE "C" NOT NULL CHECK (
        updated_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
    ),
    deleted_at TEXT COLLATE "C" CHECK (
        deleted_at IS NULL
        OR deleted_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
    ),
    CHECK (updated_at >= created_at),
    CHECK (api_base_url = base_url || '/api/registry/v1'),
    CHECK (
        (left(base_url, 7) = 'http://' AND allow_insecure_http)
        OR (left(base_url, 8) = 'https://' AND NOT allow_insecure_http)
    ),
    CHECK (kind <> 'official' OR left(base_url, 8) = 'https://'),
    CHECK (
        (status = 'active' AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at = updated_at)
    )
);

CREATE UNIQUE INDEX plugin_registry_sources_active_base_url_unique
ON plugin_registry_sources (base_url) WHERE status = 'active';

CREATE UNIQUE INDEX plugin_registry_sources_active_registry_id_unique
ON plugin_registry_sources (registry_id) WHERE status = 'active';

CREATE INDEX plugin_registry_sources_status_id_idx
ON plugin_registry_sources (status, source_id);

CREATE TABLE plugin_registry_source_trusted_keys (
    source_id TEXT COLLATE "C" NOT NULL REFERENCES plugin_registry_sources(source_id),
    key_id TEXT COLLATE "C" NOT NULL CHECK (
        octet_length(key_id) BETWEEN 1 AND 128 AND key_id = btrim(key_id)
    ),
    algorithm TEXT NOT NULL CHECK (algorithm = 'ed25519'),
    public_key TEXT NOT NULL CHECK (octet_length(public_key) BETWEEN 1 AND 683),
    fingerprint TEXT NOT NULL CHECK (fingerprint ~ '^sha256:[0-9a-f]{64}$'),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired', 'prototype-placeholder')),
    PRIMARY KEY (source_id, key_id)
);

CREATE INDEX plugin_registry_source_trusted_keys_status_idx
ON plugin_registry_source_trusted_keys (source_id, status, key_id);

CREATE INDEX events_registry_source_history_idx
ON events ((payload_json::jsonb ->> 'source_id'), sequence)
WHERE (
    event_type IN (
        'kernel.plugin_registry_source.created',
        'kernel.plugin_registry_source.replaced',
        'kernel.plugin_registry_source.deleted'
    ) OR source = 'kernel.plugin_registry_sources'
);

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

CREATE INDEX computer_quarantine_intents ON events(event_type, sequence);

CREATE INDEX computer_quarantine_operation_event ON events(((payload_json::jsonb->>'operation_id') COLLATE "C"), event_type, sequence);

CREATE INDEX computer_quarantine_job_event ON events(((payload_json::jsonb->>'job_id') COLLATE "C"), event_type, sequence);

CREATE INDEX computer_quarantine_direct_state ON computer_execution_operations(state,created_at,operation_id);

CREATE INDEX computer_quarantine_run_state ON agent_run_sequential_computer_operations(state,created_at,operation_id);

CREATE TABLE local_shell_browser_bindings (
    binding_id TEXT COLLATE "C" NOT NULL PRIMARY KEY
        CHECK (binding_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    binding_brane_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES branes(id)
        CHECK (binding_brane_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    installation_id TEXT COLLATE "C" NOT NULL
        CHECK (installation_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    actor_id TEXT COLLATE "C" NOT NULL CHECK (actor_id = 'local.node.operator'),
    shell_origin TEXT COLLATE "C" NOT NULL CHECK (
        shell_origin ~ '^http://127\.0\.0\.1:[1-9][0-9]{0,4}$'
        AND CASE WHEN shell_origin ~ '^http://127\.0\.0\.1:[1-9][0-9]{0,4}$'
            THEN substring(shell_origin FROM 18)::integer BETWEEN 1 AND 65535 ELSE false END
    ),
    credential_schema TEXT COLLATE "C" NOT NULL CHECK (
        credential_schema = 'shell.browser_binding_credential.ecdsa_p256.v2'
    ),
    public_spki_base64url TEXT COLLATE "C" NOT NULL CHECK (
        public_spki_base64url ~ '^[A-Za-z0-9_-]{122}$'
    ),
    registration_request_id TEXT COLLATE "C" NOT NULL UNIQUE
        CHECK (registration_request_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    registration_grant_id TEXT COLLATE "C" NOT NULL UNIQUE
        CHECK (registration_grant_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    registered_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    registered_at TEXT COLLATE "C" NOT NULL CHECK (
        registered_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
    ),
    lifecycle_state TEXT COLLATE "C" NOT NULL CHECK (lifecycle_state IN ('active', 'revoked')),
    latest_lifecycle_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    revocation_request_id TEXT COLLATE "C" UNIQUE
        CHECK (revocation_request_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    revoked_event_id TEXT COLLATE "C" UNIQUE REFERENCES events(id),
    revocation_reason_code TEXT COLLATE "C" CHECK (revocation_reason_code IN (
        'user_requested', 'key_lost', 'origin_rebound', 'installation_replaced', 'credential_migrated'
    )),
    revoked_at TEXT COLLATE "C" CHECK (
        revoked_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
    ),
    last_used_at TEXT COLLATE "C" CHECK (
        last_used_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
    ),
    CHECK (
        (lifecycle_state = 'active'
            AND latest_lifecycle_event_id = registered_event_id
            AND revocation_request_id IS NULL AND revoked_event_id IS NULL
            AND revocation_reason_code IS NULL AND revoked_at IS NULL)
        OR (lifecycle_state = 'revoked'
            AND revocation_request_id IS NOT NULL AND revoked_event_id IS NOT NULL
            AND latest_lifecycle_event_id = revoked_event_id
            AND revocation_reason_code IS NOT NULL AND revoked_at IS NOT NULL)
    )
);

CREATE INDEX local_shell_browser_bindings_installation_state_idx
    ON local_shell_browser_bindings (installation_id, lifecycle_state);

CREATE INDEX local_shell_browser_bindings_origin_state_idx
    ON local_shell_browser_bindings (installation_id, shell_origin, lifecycle_state);

CREATE FUNCTION protect_local_shell_browser_binding() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.lifecycle_state = 'revoked' THEN
        RAISE EXCEPTION 'local Shell browser binding revocation is terminal';
    END IF;
    IF ROW(OLD.binding_id, OLD.binding_brane_id, OLD.installation_id, OLD.actor_id,
           OLD.shell_origin, OLD.credential_schema, OLD.public_spki_base64url,
           OLD.registration_request_id, OLD.registration_grant_id,
           OLD.registered_event_id, OLD.registered_at)
        IS DISTINCT FROM
       ROW(NEW.binding_id, NEW.binding_brane_id, NEW.installation_id, NEW.actor_id,
           NEW.shell_origin, NEW.credential_schema, NEW.public_spki_base64url,
           NEW.registration_request_id, NEW.registration_grant_id,
           NEW.registered_event_id, NEW.registered_at) THEN
        RAISE EXCEPTION 'local Shell browser binding identity is immutable';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER local_shell_browser_bindings_immutable_lifecycle
    BEFORE UPDATE ON local_shell_browser_bindings
    FOR EACH ROW EXECUTE FUNCTION protect_local_shell_browser_binding();

CREATE INDEX shell_binding_registered_binding_id_idx ON events (((payload_json::jsonb->>'binding_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_binding_brane_id_idx ON events (((payload_json::jsonb->>'binding_brane_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_registration_request_id_idx ON events (((payload_json::jsonb->>'registration_request_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_registration_grant_id_idx ON events (((payload_json::jsonb->>'registration_grant_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_installation_id_idx ON events (((payload_json::jsonb->>'installation_id') COLLATE "C"), created_at DESC, ((payload_json::jsonb->>'binding_id') COLLATE "C"))
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_revoked_binding_id_idx ON events (((payload_json::jsonb->>'binding_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.revoked.v1';

CREATE INDEX shell_binding_revoked_revocation_request_id_idx ON events (((payload_json::jsonb->>'revocation_request_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.revoked.v1';

CREATE TABLE conversation_agent_turn_attachments (
    turn_id TEXT NOT NULL REFERENCES conversation_agent_turns(turn_id) ON DELETE CASCADE
        CHECK (length(turn_id) = 36),
    position BIGINT NOT NULL CHECK (position BETWEEN 1 AND 8),
    relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id) CHECK (length(relation_id) = 36),
    artifact_id TEXT NOT NULL REFERENCES branes(id) CHECK (length(artifact_id) = 36),
    artifact_version_id TEXT NOT NULL REFERENCES branes(id) CHECK (length(artifact_version_id) = 36),
    content_object_id TEXT NOT NULL CHECK (content_object_id ~ '^[0-9a-f]{64}$'),
    display_name TEXT NOT NULL CHECK (
        octet_length(display_name) BETWEEN 1 AND 255 AND display_name = btrim(display_name)
    ),
    media_type TEXT NOT NULL CHECK (
        octet_length(media_type) BETWEEN 1 AND 127 AND media_type = btrim(media_type)
    ),
    size_bytes BIGINT NOT NULL CHECK (size_bytes BETWEEN 0 AND 16777216),
    egress_confirmed BIGINT NOT NULL CHECK (egress_confirmed = 1),
    PRIMARY KEY (turn_id, position),
    UNIQUE (turn_id, artifact_version_id)
);

CREATE INDEX conversation_agent_turn_attachments_version_idx
ON conversation_agent_turn_attachments (artifact_version_id, turn_id);

CREATE TABLE local_managed_contexts (
    context_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    ownership_relation_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES relations(id),
    local_principal_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    configuration_digest TEXT COLLATE "C" NOT NULL CHECK (length(configuration_digest) = 64),
    service_origin TEXT COLLATE "C" NOT NULL,
    store_id TEXT COLLATE "C" NOT NULL,
    history_id TEXT COLLATE "C" NOT NULL,
    remote_context_id TEXT COLLATE "C" NOT NULL,
    issuer TEXT COLLATE "C" NOT NULL,
    discovery_url TEXT COLLATE "C" NOT NULL,
    client_id TEXT COLLATE "C" NOT NULL,
    redirect_uri TEXT COLLATE "C" NOT NULL,
    signing_algorithm TEXT COLLATE "C" NOT NULL,
    resource TEXT COLLATE "C" NOT NULL,
    issuer_ca_file TEXT COLLATE "C",
    service_ca_file TEXT COLLATE "C",
    remote_principal_id TEXT COLLATE "C" NOT NULL,
    remote_private_space_id TEXT COLLATE "C" NOT NULL,
    state TEXT COLLATE "C" NOT NULL CHECK (state IN ('active', 'left')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    joined_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    UNIQUE (local_principal_id, configuration_digest, remote_principal_id, remote_private_space_id)
);

CREATE TABLE local_node_bindings (
    binding_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    context_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES local_managed_contexts(context_id),
    local_principal_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    credential_id TEXT COLLATE "C" NOT NULL UNIQUE,
    revision BIGINT NOT NULL CHECK (revision >= 1),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object'),
    prepared_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id)
);

CREATE INDEX local_managed_context_event_lookup ON events
    (event_type, ((payload_json::jsonb->>'context_id') COLLATE "C"), sequence);

CREATE INDEX local_managed_context_exact_join_lookup ON events
    (event_type, ((payload_json::jsonb->>'local_principal_id') COLLATE "C"),
     ((payload_json::jsonb->>'remote_principal_id') COLLATE "C"));

CREATE INDEX local_node_event_lookup ON events
    (event_type, ((payload_json::jsonb->>'binding_id') COLLATE "C"), sequence);

CREATE TABLE origin_attempt_custody (
    custody_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    context_id TEXT COLLATE "C" NOT NULL REFERENCES local_managed_contexts(context_id),
    local_principal_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    store_id TEXT COLLATE "C" NOT NULL,
    history_id TEXT COLLATE "C" NOT NULL,
    node_id TEXT COLLATE "C" NOT NULL,
    operation_id TEXT COLLATE "C" NOT NULL,
    attempt_id TEXT COLLATE "C" NOT NULL,
    custody_state TEXT COLLATE "C" NOT NULL CHECK (custody_state IN ('unresolved', 'settled', 'disposed')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object'),
    prepared_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    UNIQUE (store_id, history_id, node_id, operation_id, attempt_id)
);

CREATE INDEX origin_custody_event_lookup ON events
    (event_type, ((payload_json::jsonb->>'custody_id') COLLATE "C"), sequence);

CREATE INDEX origin_custody_preparation_lookup ON events
    (event_type, ((payload_json::jsonb#>>'{preparation,binding,operation_id}') COLLATE "C"),
     ((payload_json::jsonb#>>'{preparation,binding,attempt_id}') COLLATE "C"));
