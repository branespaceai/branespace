CREATE TABLE core_write_serialization (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    event_head BIGINT NOT NULL CHECK (event_head >= 0)
);

INSERT INTO core_write_serialization VALUES (1, 0);

CREATE FUNCTION next_core_event_sequence() RETURNS BIGINT LANGUAGE plpgsql AS $$
DECLARE next_sequence BIGINT;
BEGIN
    UPDATE core_write_serialization SET event_head = event_head + 1
        WHERE singleton = 1 RETURNING event_head INTO next_sequence;
    IF next_sequence IS NULL THEN
        RAISE EXCEPTION 'Core event ordering is unavailable';
    END IF;
    RETURN next_sequence;
END;
$$;

CREATE TABLE events (
    sequence BIGINT PRIMARY KEY CHECK (sequence > 0),
    id TEXT NOT NULL UNIQUE CHECK (length(btrim(id)) > 0 AND id = btrim(id)),
    event_type TEXT NOT NULL CHECK (length(btrim(event_type)) > 0 AND event_type = btrim(event_type)),
    actor_id TEXT CHECK (actor_id IS NULL OR (length(btrim(actor_id)) > 0 AND actor_id = btrim(actor_id))),
    source TEXT NOT NULL CHECK (length(btrim(source)) > 0 AND source = btrim(source)),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object'),
    created_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')
);

CREATE INDEX events_event_type_idx ON events(event_type);

CREATE FUNCTION assign_core_event_sequence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.sequence := next_core_event_sequence();
    RETURN NEW;
END;
$$;

CREATE TRIGGER events_order_insert BEFORE INSERT ON events
    FOR EACH ROW EXECUTE FUNCTION assign_core_event_sequence();

CREATE FUNCTION reject_core_event_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'events are append-only';
END;
$$;

CREATE TRIGGER events_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_core_event_mutation();

CREATE TABLE branes (
    id TEXT PRIMARY KEY CHECK (length(btrim(id)) > 0 AND id = btrim(id)),
    brane_type TEXT NOT NULL CHECK (length(btrim(brane_type)) > 0 AND brane_type = btrim(brane_type)),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    created_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')
);

CREATE INDEX branes_type_created_idx ON branes(brane_type, created_at);

CREATE TABLE relations (
    id TEXT PRIMARY KEY,
    relation_type TEXT NOT NULL,
    source_event_id TEXT NOT NULL REFERENCES events(id),
    created_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    weight DOUBLE PRECISION NOT NULL DEFAULT 1 CHECK (weight >= 0),
    schema_version INTEGER NOT NULL DEFAULT 1 CHECK (schema_version > 0)
);

CREATE TABLE relation_participants (
    relation_id TEXT NOT NULL REFERENCES relations(id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position > 0),
    role TEXT NOT NULL,
    target_type TEXT NOT NULL CHECK (target_type IN (
        'brane', 'event', 'job', 'run', 'move', 'object', 'plugin', 'capability', 'policy', 'device'
    )),
    target_id TEXT NOT NULL,
    PRIMARY KEY (relation_id, position),
    UNIQUE (relation_id, target_type, target_id)
);

CREATE INDEX relation_participants_target_idx ON relation_participants(target_type, target_id, relation_id);

CREATE FUNCTION validate_brane_participant() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.target_type = 'brane' AND NOT EXISTS (SELECT 1 FROM branes WHERE id = NEW.target_id) THEN
        RAISE EXCEPTION 'brane relation participant target not found';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER relation_participants_brane_guard BEFORE INSERT OR UPDATE ON relation_participants
    FOR EACH ROW EXECUTE FUNCTION validate_brane_participant();

CREATE TABLE conversation_agent_sessions (
    conversation_id TEXT PRIMARY KEY REFERENCES branes(id),
    title_override TEXT,
    archived BOOLEAN NOT NULL DEFAULT FALSE,
    revision BIGINT NOT NULL CHECK (revision > 0),
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    latest_event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE command_idempotency (
    command_name TEXT NOT NULL,
    command_origin TEXT NOT NULL,
    authority_scope TEXT NOT NULL,
    profile_namespace TEXT NOT NULL DEFAULT '',
    caller_plugin_id TEXT NOT NULL DEFAULT '',
    capability_name TEXT NOT NULL DEFAULT '',
    requested_provider_id TEXT NOT NULL DEFAULT '',
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 128),
    request_digest TEXT NOT NULL CHECK (request_digest ~ '^sha256:[0-9a-f]{64}$'),
    state TEXT NOT NULL CHECK (state IN ('in_progress', 'completed', 'failed')),
    selected_provider_id TEXT NOT NULL DEFAULT '',
    invocation_id TEXT NOT NULL DEFAULT '',
    trace_event_id TEXT NOT NULL DEFAULT '',
    trace_event_sequence BIGINT CHECK (trace_event_sequence > 0),
    failure_category TEXT NOT NULL DEFAULT '',
    failure_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    CHECK ((trace_event_id = '') = (trace_event_sequence IS NULL)),
    PRIMARY KEY (command_name, command_origin, authority_scope, profile_namespace,
        caller_plugin_id, capability_name, requested_provider_id, idempotency_key)
);

CREATE INDEX command_idempotency_expiry_idx ON command_idempotency(expires_at);

CREATE TABLE resource_ownerships (
    resource_id TEXT PRIMARY KEY REFERENCES branes(id),
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    ownership_relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id),
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    CHECK (resource_id <> principal_id AND resource_id <> private_space_id),
    CHECK (principal_id <> private_space_id)
);

CREATE INDEX resource_ownerships_scope_idx
    ON resource_ownerships(principal_id, private_space_id, resource_id);

CREATE TABLE managed_memberships (
    context_id TEXT COLLATE "C" NOT NULL,
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL UNIQUE REFERENCES branes(id),
    ownership_relation_id TEXT NOT NULL REFERENCES relations(id),
    binding_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    state TEXT NOT NULL CHECK (state IN ('active', 'revoked')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    PRIMARY KEY (context_id, principal_id),
    CHECK (principal_id <> private_space_id)
);

CREATE TABLE managed_identity_bindings (
    context_id TEXT COLLATE "C" NOT NULL,
    issuer TEXT COLLATE "C" NOT NULL,
    subject TEXT COLLATE "C" NOT NULL,
    principal_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    PRIMARY KEY (context_id, issuer, subject),
    FOREIGN KEY (context_id, principal_id)
        REFERENCES managed_memberships(context_id, principal_id)
);

CREATE TABLE plugin_lifecycle (
    plugin_id TEXT COLLATE "C" PRIMARY KEY CHECK (length(btrim(plugin_id)) > 0 AND plugin_id = btrim(plugin_id)),
    name TEXT NOT NULL CHECK (length(btrim(name)) > 0 AND name = btrim(name)),
    version TEXT NOT NULL CHECK (length(btrim(version)) > 0 AND version = btrim(version)),
    state TEXT NOT NULL CHECK (state IN ('installed', 'enabled', 'disabled')),
    source_root TEXT NOT NULL CHECK (length(btrim(source_root)) > 0 AND source_root = btrim(source_root)),
    manifest_path TEXT NOT NULL CHECK (length(btrim(manifest_path)) > 0 AND manifest_path = btrim(manifest_path)),
    installed_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    updated_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')
);

CREATE INDEX plugin_lifecycle_state_idx ON plugin_lifecycle(state, plugin_id);

CREATE TABLE settings (
    scope_type TEXT COLLATE "C" NOT NULL CHECK (length(btrim(scope_type)) > 0 AND scope_type = btrim(scope_type)),
    scope_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(scope_id)) > 0 AND scope_id = btrim(scope_id)),
    key TEXT COLLATE "C" NOT NULL CHECK (length(btrim(key)) > 0 AND key = btrim(key)),
    value_json TEXT NOT NULL CHECK (value_json::jsonb IS NOT NULL),
    created_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    updated_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    PRIMARY KEY (scope_type, scope_id, key)
);

CREATE INDEX settings_scope_idx ON settings(scope_type, scope_id);

CREATE TABLE jobs (
    id TEXT COLLATE "C" PRIMARY KEY CHECK (length(btrim(id)) > 0 AND id = btrim(id)),
    job_type TEXT NOT NULL CHECK (length(btrim(job_type)) > 0 AND job_type = btrim(job_type)),
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object'),
    created_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    updated_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')
);

CREATE INDEX jobs_state_idx ON jobs(state);

CREATE TABLE runs (
    id TEXT COLLATE "C" PRIMARY KEY CHECK (length(btrim(id)) > 0 AND id = btrim(id)),
    job_id TEXT COLLATE "C" NOT NULL REFERENCES jobs(id)
        CHECK (length(btrim(job_id)) > 0 AND job_id = btrim(job_id)),
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    created_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    updated_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')
);

CREATE INDEX runs_job_id_idx ON runs(job_id);

CREATE INDEX runs_state_idx ON runs(state);

CREATE TABLE moves (
    id TEXT COLLATE "C" PRIMARY KEY CHECK (length(btrim(id)) > 0 AND id = btrim(id)),
    run_id TEXT COLLATE "C" NOT NULL REFERENCES runs(id)
        CHECK (length(btrim(run_id)) > 0 AND run_id = btrim(run_id)),
    sequence BIGINT NOT NULL CHECK (sequence > 0),
    move_type TEXT NOT NULL CHECK (length(btrim(move_type)) > 0 AND move_type = btrim(move_type)),
    state TEXT NOT NULL CHECK (state IN ('pending', 'running', 'completed', 'failed', 'skipped')),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object'),
    created_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    updated_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    UNIQUE (run_id, sequence)
);

CREATE INDEX moves_state_idx ON moves(state);

CREATE TABLE permission_grants (
    caller_plugin_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(caller_plugin_id)) > 0 AND caller_plugin_id = btrim(caller_plugin_id)),
    capability_name TEXT COLLATE "C" NOT NULL CHECK (length(btrim(capability_name)) > 0 AND capability_name = btrim(capability_name)),
    risk_class TEXT COLLATE "C" NOT NULL CHECK (risk_class IN ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    granted_by TEXT CHECK (granted_by IS NULL OR (length(btrim(granted_by)) > 0 AND granted_by = btrim(granted_by))),
    granted_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"') CHECK (length(btrim(granted_at)) > 0 AND granted_at = btrim(granted_at)),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'revoked')),
    revoked_by TEXT CHECK (revoked_by IS NULL OR (length(btrim(revoked_by)) > 0 AND revoked_by = btrim(revoked_by))),
    revoked_at TEXT CHECK (revoked_at IS NULL OR (length(btrim(revoked_at)) > 0 AND revoked_at = btrim(revoked_at))),
    PRIMARY KEY (caller_plugin_id, capability_name, risk_class),
    CHECK ((status = 'active' AND revoked_by IS NULL AND revoked_at IS NULL) OR (status = 'revoked' AND revoked_at IS NOT NULL))
);

CREATE INDEX permission_grants_capability_idx ON permission_grants(capability_name, risk_class);

CREATE INDEX permission_grants_status_idx ON permission_grants(status, capability_name, risk_class);

CREATE TABLE scoped_permission_grants (
    caller_plugin_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(caller_plugin_id)) > 0 AND caller_plugin_id = btrim(caller_plugin_id)),
    capability_name TEXT COLLATE "C" NOT NULL CHECK (length(btrim(capability_name)) > 0 AND capability_name = btrim(capability_name)),
    risk_class TEXT COLLATE "C" NOT NULL CHECK (risk_class IN ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    authority_scope_schema_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(authority_scope_schema_id)) > 0 AND authority_scope_schema_id = btrim(authority_scope_schema_id)),
    authority_scope_json TEXT NOT NULL CHECK (jsonb_typeof(authority_scope_json::jsonb) = 'object'),
    authority_scope_digest TEXT COLLATE "C" NOT NULL CHECK (authority_scope_digest ~ '^sha256:[0-9a-f]{64}$'),
    granted_by TEXT CHECK (granted_by IS NULL OR (length(btrim(granted_by)) > 0 AND granted_by = btrim(granted_by))),
    granted_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"') CHECK (length(btrim(granted_at)) > 0 AND granted_at = btrim(granted_at)),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'revoked')),
    revoked_by TEXT CHECK (revoked_by IS NULL OR (length(btrim(revoked_by)) > 0 AND revoked_by = btrim(revoked_by))),
    revoked_at TEXT CHECK (revoked_at IS NULL OR (length(btrim(revoked_at)) > 0 AND revoked_at = btrim(revoked_at))),
    PRIMARY KEY (caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest),
    CHECK ((status = 'active' AND revoked_by IS NULL AND revoked_at IS NULL) OR (status = 'revoked' AND revoked_at IS NOT NULL))
);

CREATE INDEX scoped_permission_grants_status_idx ON scoped_permission_grants(status, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest);

CREATE TABLE connections (
    connection_id TEXT COLLATE "C" PRIMARY KEY CHECK (connection_id ~ '^conn_[0-9a-f]{32}$'),
    display_name TEXT COLLATE "C" NOT NULL CHECK (length(btrim(display_name)) > 0 AND display_name = btrim(display_name)),
    connection_type_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(connection_type_id)) > 0 AND connection_type_id = btrim(connection_type_id)),
    declaring_plugin_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(declaring_plugin_id)) > 0 AND declaring_plugin_id = btrim(declaring_plugin_id)),
    connection_type_digest TEXT COLLATE "C" NOT NULL CHECK (connection_type_digest ~ '^sha256:[0-9a-f]{64}$'),
    status TEXT NOT NULL CHECK (status IN ('active', 'disabled', 'deleted')),
    settings_json TEXT NOT NULL CHECK (jsonb_typeof(settings_json::jsonb) = 'object'),
    secret_refs_json TEXT NOT NULL CHECK (jsonb_typeof(secret_refs_json::jsonb) = 'object'),
    created_at TEXT NOT NULL CHECK (created_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'),
    updated_at TEXT NOT NULL CHECK (updated_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'),
    disabled_at TEXT CHECK (disabled_at IS NULL OR disabled_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'),
    deleted_at TEXT CHECK (deleted_at IS NULL OR deleted_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'),
    CHECK (updated_at >= created_at),
    CHECK (disabled_at IS NULL OR (disabled_at >= created_at AND updated_at >= disabled_at)),
    CHECK (deleted_at IS NULL OR (deleted_at >= created_at AND updated_at >= deleted_at)),
    CHECK ((status = 'active' AND disabled_at IS NULL AND deleted_at IS NULL)
        OR (status = 'disabled' AND disabled_at IS NOT NULL AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at IS NOT NULL))
);

CREATE INDEX connections_type_status_idx ON connections(connection_type_id, status);

CREATE TABLE connection_defaults (
    connection_type_id TEXT COLLATE "C" PRIMARY KEY CHECK (length(btrim(connection_type_id)) > 0 AND connection_type_id = btrim(connection_type_id)),
    connection_id TEXT COLLATE "C" NOT NULL REFERENCES connections(connection_id),
    set_at TEXT NOT NULL CHECK (set_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$')
);

CREATE TABLE agent_run_model_only_composition_presets (
    preset_id TEXT COLLATE "C" PRIMARY KEY CHECK (preset_id ~ '^preset_[0-9a-f]{32}$'),
    display_name TEXT NOT NULL CHECK (octet_length(display_name) BETWEEN 1 AND 128 AND display_name = btrim(display_name)),
    agent_provider_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(agent_provider_id) BETWEEN 1 AND 255 AND agent_provider_id = btrim(agent_provider_id)),
    agent_provider_plugin_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(agent_provider_plugin_id) BETWEEN 1 AND 255 AND agent_provider_plugin_id = btrim(agent_provider_plugin_id)),
    model_provider_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(model_provider_id) BETWEEN 1 AND 255 AND model_provider_id = btrim(model_provider_id)),
    model_provider_plugin_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(model_provider_plugin_id) BETWEEN 1 AND 255 AND model_provider_plugin_id = btrim(model_provider_plugin_id)),
    model_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(model_id) BETWEEN 1 AND 255 AND model_id = btrim(model_id)),
    revision TEXT COLLATE "C" NOT NULL UNIQUE CHECK (revision ~ '^rev_[0-9a-f]{32}$'),
    status TEXT NOT NULL CHECK (status IN ('active', 'deleted')),
    created_at TEXT NOT NULL CHECK (created_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    updated_at TEXT NOT NULL CHECK (updated_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    deleted_at TEXT CHECK (deleted_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    CHECK (updated_at >= created_at),
    CHECK ((status = 'active' AND deleted_at IS NULL) OR (status = 'deleted' AND deleted_at IS NOT NULL AND deleted_at >= created_at))
);

CREATE INDEX model_only_presets_status_updated_idx ON agent_run_model_only_composition_presets(status, updated_at, preset_id);

CREATE TABLE agent_run_model_only_composition_preset_default (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    preset_id TEXT COLLATE "C" NOT NULL REFERENCES agent_run_model_only_composition_presets(preset_id),
    preset_revision TEXT COLLATE "C" NOT NULL CHECK (preset_revision ~ '^rev_[0-9a-f]{32}$'),
    set_at TEXT NOT NULL CHECK (set_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$')
);

CREATE TABLE conversation_agent_turns (
    turn_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    conversation_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    submitted_message_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES branes(id),
    submitted_content_object_id TEXT COLLATE "C" NOT NULL CHECK (submitted_content_object_id ~ '^[0-9a-f]{64}$'),
    preset_id TEXT COLLATE "C" NOT NULL CHECK (preset_id ~ '^preset_[0-9a-f]{32}$'),
    preset_revision TEXT COLLATE "C" NOT NULL CHECK (preset_revision ~ '^rev_[0-9a-f]{32}$'),
    preset_display_name TEXT NOT NULL CHECK (octet_length(preset_display_name) BETWEEN 1 AND 128 AND preset_display_name = btrim(preset_display_name)),
    agent_provider_id TEXT COLLATE "C" NOT NULL,
    agent_provider_plugin_id TEXT COLLATE "C" NOT NULL,
    conversation_authority_agent_provider_id TEXT COLLATE "C" NOT NULL,
    conversation_authority_agent_provider_plugin_id TEXT COLLATE "C" NOT NULL,
    web_presenter_session_id TEXT,
    model_provider_id TEXT COLLATE "C" NOT NULL,
    model_provider_plugin_id TEXT COLLATE "C" NOT NULL,
    model_id TEXT COLLATE "C" NOT NULL,
    execution_profile TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued','running','cancellation_requested','cancelled','completed','failed','outcome_unknown')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    command_origin TEXT NOT NULL CHECK (command_origin IN ('local.cli','local.http','remote.channel','managed.http')),
    claimed_generation_id TEXT COLLATE "C" CHECK (claimed_generation_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
    agent_run_invocation_id TEXT COLLATE "C" CHECK (agent_run_invocation_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
    job_id TEXT COLLATE "C" REFERENCES jobs(id),
    run_id TEXT COLLATE "C" REFERENCES runs(id),
    move_id TEXT COLLATE "C" REFERENCES moves(id),
    output_message_id TEXT COLLATE "C" UNIQUE REFERENCES branes(id),
    output_content_object_id TEXT COLLATE "C" CHECK (output_content_object_id ~ '^[0-9a-f]{64}$'),
    accepted_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    accepted_event_sequence BIGINT NOT NULL UNIQUE CHECK (accepted_event_sequence >= 1),
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    latest_event_sequence BIGINT NOT NULL CHECK (latest_event_sequence >= accepted_event_sequence),
    reason_code TEXT NOT NULL CHECK (reason_code ~ '^[a-z][a-z0-9_]{0,63}$'),
    reason TEXT NOT NULL CHECK (octet_length(reason) BETWEEN 1 AND 256 AND reason = btrim(reason)),
    created_at TEXT NOT NULL CHECK (created_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    updated_at TEXT NOT NULL CHECK (updated_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    started_at TEXT CHECK (started_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    terminal_at TEXT CHECK (terminal_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    CHECK (updated_at >= created_at AND (started_at IS NULL OR started_at >= created_at)
        AND (terminal_at IS NULL OR terminal_at >= COALESCE(started_at, created_at))),
    CHECK (
        (state = 'queued' AND claimed_generation_id IS NULL AND agent_run_invocation_id IS NULL
            AND job_id IS NULL AND run_id IS NULL AND move_id IS NULL AND output_message_id IS NULL
            AND output_content_object_id IS NULL AND started_at IS NULL AND terminal_at IS NULL)
        OR (state IN ('running','cancellation_requested') AND claimed_generation_id IS NOT NULL
            AND output_message_id IS NULL AND output_content_object_id IS NULL AND started_at IS NOT NULL AND terminal_at IS NULL)
        OR (state = 'completed' AND claimed_generation_id IS NOT NULL AND agent_run_invocation_id IS NOT NULL
            AND job_id IS NOT NULL AND run_id IS NOT NULL AND move_id IS NOT NULL AND output_message_id IS NOT NULL
            AND output_content_object_id IS NOT NULL AND started_at IS NOT NULL AND terminal_at IS NOT NULL)
        OR (state IN ('failed','outcome_unknown') AND claimed_generation_id IS NOT NULL
            AND output_message_id IS NULL AND output_content_object_id IS NULL AND started_at IS NOT NULL AND terminal_at IS NOT NULL)
        OR (state = 'cancelled' AND output_message_id IS NULL AND output_content_object_id IS NULL AND terminal_at IS NOT NULL
            AND ((claimed_generation_id IS NULL AND started_at IS NULL) OR (claimed_generation_id IS NOT NULL AND started_at IS NOT NULL)))
    ),
    history_id TEXT COLLATE "C" NOT NULL
);

ALTER TABLE conversation_agent_turns ADD CHECK (
    octet_length(agent_provider_id) BETWEEN 1 AND 255 AND agent_provider_id = btrim(agent_provider_id)
    AND octet_length(agent_provider_plugin_id) BETWEEN 1 AND 255 AND agent_provider_plugin_id = btrim(agent_provider_plugin_id)
    AND octet_length(conversation_authority_agent_provider_id) BETWEEN 1 AND 255 AND conversation_authority_agent_provider_id = btrim(conversation_authority_agent_provider_id)
    AND octet_length(conversation_authority_agent_provider_plugin_id) BETWEEN 1 AND 255 AND conversation_authority_agent_provider_plugin_id = btrim(conversation_authority_agent_provider_plugin_id)
    AND octet_length(model_provider_id) BETWEEN 1 AND 255 AND model_provider_id = btrim(model_provider_id)
    AND octet_length(model_provider_plugin_id) BETWEEN 1 AND 255 AND model_provider_plugin_id = btrim(model_provider_plugin_id)
    AND octet_length(model_id) BETWEEN 1 AND 255 AND model_id = btrim(model_id)
    AND conversation_authority_agent_provider_plugin_id = agent_provider_plugin_id
);

CREATE INDEX conversation_turn_sequence_idx ON conversation_agent_turns(conversation_id, accepted_event_sequence);

CREATE TABLE conversation_routing_attempts (
    attempt_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    conversation_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    request_key_digest TEXT COLLATE "C" NOT NULL UNIQUE,
    state TEXT NOT NULL, revision BIGINT NOT NULL CHECK (revision > 0),
    turn_id TEXT COLLATE "C" UNIQUE REFERENCES branes(id),
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object')
);

CREATE UNIQUE INDEX conversation_routing_active ON conversation_routing_attempts(conversation_id)
WHERE state IN ('reserved','classifying','selected','dispatching');

CREATE TABLE conversation_pending_inputs (
    input_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    session_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    mode TEXT NOT NULL CHECK (mode IN ('queue','steer')),
    revision BIGINT NOT NULL CHECK (revision > 0),
    state TEXT NOT NULL CHECK (state IN ('pending','dispatching','running','applied','held','completed','removed')),
    position BIGINT NOT NULL CHECK (position > 0), command_object_id TEXT NOT NULL,
    request_digest TEXT NOT NULL, target_turn_id TEXT COLLATE "C" REFERENCES branes(id),
    turn_id TEXT COLLATE "C" REFERENCES branes(id), reason TEXT,
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id)
);

CREATE TABLE scheduled_task_definitions (
    definition_id TEXT COLLATE "C" PRIMARY KEY REFERENCES events(id),
    schedule_id TEXT COLLATE "C" NOT NULL, content_object_id TEXT COLLATE "C" NOT NULL,
    UNIQUE(schedule_id, definition_id)
);

CREATE TABLE scheduled_occurrences (
    occurrence_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    definition_id TEXT COLLATE "C" NOT NULL REFERENCES scheduled_task_definitions(definition_id),
    revision BIGINT NOT NULL CHECK (revision > 0), due_at TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('claimed','running','completed','failed','cancelled','outcome_unknown','skipped')),
    session_id TEXT COLLATE "C", turn_id TEXT COLLATE "C", reason TEXT,
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id), UNIQUE(definition_id, due_at),
    CHECK(turn_id IS NULL OR session_id IS NOT NULL)
);

CREATE INDEX direct_pending_session ON conversation_pending_inputs(session_id);

CREATE INDEX direct_occurrence_session ON scheduled_occurrences(session_id);

CREATE TABLE enrolled_nodes (
    node_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    ownership_relation_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES relations(id),
    store_id TEXT COLLATE "C" NOT NULL,
    history_id TEXT COLLATE "C" NOT NULL,
    context_id TEXT COLLATE "C" NOT NULL,
    principal_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    private_space_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    credential_id TEXT COLLATE "C" NOT NULL UNIQUE,
    verifier_digest TEXT COLLATE "C" NOT NULL CHECK (length(verifier_digest) = 64),
    state TEXT COLLATE "C" NOT NULL CHECK (state IN ('active', 'revoked')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    enrollment_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    FOREIGN KEY (context_id, principal_id) REFERENCES managed_memberships(context_id, principal_id)
);

CREATE TABLE enrolled_node_credentials (
    credential_id TEXT COLLATE "C" PRIMARY KEY,
    verifier_digest TEXT COLLATE "C" NOT NULL UNIQUE CHECK (length(verifier_digest) = 64),
    node_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    purpose TEXT COLLATE "C" NOT NULL CHECK (purpose IN ('new_work', 'prior_attempt_evidence')),
    source_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id)
);

CREATE TABLE prior_attempt_authorities (
    authority_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    node_relation_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES relations(id),
    node_id TEXT COLLATE "C" NOT NULL REFERENCES enrolled_nodes(node_id),
    store_id TEXT COLLATE "C" NOT NULL,
    history_id TEXT COLLATE "C" NOT NULL,
    context_id TEXT COLLATE "C" NOT NULL,
    principal_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    private_space_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    operation_id TEXT COLLATE "C" NOT NULL,
    attempt_id TEXT COLLATE "C" NOT NULL,
    origin_generation TEXT COLLATE "C" NOT NULL,
    evidence_contract TEXT COLLATE "C" NOT NULL,
    credential_id TEXT COLLATE "C" NOT NULL UNIQUE,
    verifier_digest TEXT COLLATE "C" NOT NULL CHECK (length(verifier_digest) = 64),
    intake_state TEXT COLLATE "C" NOT NULL CHECK (intake_state IN ('active', 'revoked')),
    custody_state TEXT COLLATE "C" NOT NULL CHECK (custody_state IN ('unresolved', 'settled', 'disposed')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    retained_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    UNIQUE (store_id, history_id, node_id, operation_id, attempt_id)
);

CREATE INDEX enrolled_node_event_lookup
    ON events (event_type, ((payload_json::jsonb ->> 'node_id') COLLATE "C"), sequence);

CREATE INDEX prior_attempt_authority_event_lookup
    ON events (event_type, ((payload_json::jsonb ->> 'authority_id') COLLATE "C"), sequence);

CREATE TABLE operational_failures (
    failure_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    problem_key TEXT COLLATE "C" NOT NULL,
    active SMALLINT NOT NULL CHECK (active IN (0, 1)),
    revision BIGINT NOT NULL CHECK (revision > 0),
    event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object')
);

CREATE UNIQUE INDEX operational_failures_active_key ON operational_failures(problem_key) WHERE active = 1;

CREATE INDEX operational_failures_active_page ON operational_failures(active, failure_id);

CREATE INDEX operational_failures_problem_history ON operational_failures(problem_key, event_sequence DESC);

CREATE INDEX operational_failures_latest_event ON operational_failures(event_sequence);

CREATE TABLE operational_failure_observations (
    receipt_id TEXT COLLATE "C" PRIMARY KEY,
    event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object')
);

CREATE TABLE operational_failure_requests (
    request_id TEXT COLLATE "C" PRIMARY KEY,
    failure_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object')
);

CREATE TABLE operational_failure_projection (
    singleton SMALLINT PRIMARY KEY CHECK (singleton = 1),
    event_sequence BIGINT NOT NULL DEFAULT 0 CHECK (event_sequence >= 0),
    episode_count BIGINT NOT NULL DEFAULT 0 CHECK (episode_count >= 0),
    active_count BIGINT NOT NULL DEFAULT 0 CHECK (active_count >= 0),
    observation_count BIGINT NOT NULL DEFAULT 0 CHECK (observation_count >= 0),
    request_count BIGINT NOT NULL DEFAULT 0 CHECK (request_count >= 0)
);

INSERT INTO operational_failure_projection(singleton) VALUES (1);

CREATE INDEX operational_failure_event_watermark ON events(sequence)
    WHERE source = 'kernel.operational_failures';

CREATE INDEX operational_failure_event_history
    ON events(((payload_json::jsonb->>'failure_id') COLLATE "C"), sequence)
    WHERE source = 'kernel.operational_failures';

CREATE TABLE private_conversation_deletions (
    conversation_id TEXT COLLATE "C" PRIMARY KEY,
    principal_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    private_space_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    conversation_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    ownership_relation_id TEXT COLLATE "C" NOT NULL,
    ownership_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    deletion_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    previous_revision BIGINT NOT NULL CHECK (previous_revision > 0),
    command_origin TEXT NOT NULL CHECK (command_origin IN ('local.cli', 'local.http', 'managed.http'))
);

CREATE INDEX private_conversation_deletions_scope
ON private_conversation_deletions(principal_id, private_space_id, conversation_id);

CREATE TABLE conversation_agent_session_content_deletions (
    session_id TEXT COLLATE "C" NOT NULL,
    content_object_id TEXT COLLATE "C" NOT NULL CHECK (content_object_id ~ '^[0-9a-f]{64}$'),
    deletion_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (session_id, content_object_id)
);

CREATE INDEX conversation_content_deletions_created
ON conversation_agent_session_content_deletions(created_at, session_id, content_object_id);

CREATE TABLE managed_pending_input_origins (
    input_id TEXT COLLATE "C" PRIMARY KEY REFERENCES conversation_pending_inputs(input_id) ON DELETE CASCADE,
    session_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    store_id TEXT COLLATE "C" NOT NULL,
    history_id TEXT COLLATE "C" NOT NULL,
    context_id TEXT COLLATE "C" NOT NULL,
    principal_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    private_space_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    node_id TEXT COLLATE "C" NOT NULL REFERENCES enrolled_nodes(node_id),
    enrollment_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id)
);

CREATE INDEX managed_pending_origin_session ON managed_pending_input_origins(session_id);

CREATE TABLE conversation_input_controls (
    session_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    revision BIGINT NOT NULL CHECK (revision > 0),
    paused BOOLEAN NOT NULL,
    reviewed_turn_id TEXT COLLATE "C" REFERENCES branes(id),
    latest_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    history_id TEXT COLLATE "C" NOT NULL,
    PRIMARY KEY (history_id, session_id)
);

CREATE INDEX managed_pending_input_events ON events
    (event_type, ((payload_json::jsonb->>'input_id') COLLATE "C"), sequence);

CREATE INDEX managed_pending_control_events ON events
    (event_type, ((payload_json::jsonb->>'session_id') COLLATE "C"), sequence);

CREATE UNIQUE INDEX events_native_stat_invocation ON events
    (((payload_json::jsonb ->> 'invocation_id') COLLATE "C"))
    WHERE event_type = 'kernel.native_stats.recorded' AND source = 'kernel.native_stats';

CREATE INDEX events_native_stat_created ON events (created_at, id)
    WHERE event_type = 'kernel.native_stats.recorded' AND source = 'kernel.native_stats';

CREATE INDEX events_native_stat_run_intent ON events
    (((payload_json::jsonb ->> 'job_id') COLLATE "C"),
     ((payload_json::jsonb ->> 'run_id') COLLATE "C"))
    WHERE event_type = 'kernel.agent.move.model_inference.intent_recorded'
      AND source = 'kernel.agent.runtime';

CREATE INDEX events_native_stat_model_started ON events
    (((payload_json::jsonb ->> 'invocation_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.model.invocation.started' AND source = 'kernel.model.invocation';

CREATE INDEX events_native_stat_attempt_day ON events (event_type, source, created_at);

CREATE TABLE native_stat_metrics (
    metric_id TEXT COLLATE "C" PRIMARY KEY,
    label TEXT NOT NULL,
    unit TEXT NOT NULL,
    numeric_kind TEXT NOT NULL CHECK (numeric_kind IN ('integer', 'real'))
);

INSERT INTO native_stat_metrics (metric_id, label, unit, numeric_kind) VALUES
    ('ai.tokens.input', 'Input tokens', 'tokens', 'integer'),
    ('ai.tokens.output', 'Output tokens', 'tokens', 'integer');

CREATE TABLE native_stat_observations (
    source_event_id TEXT COLLATE "C" PRIMARY KEY REFERENCES events(id),
    invocation_id TEXT COLLATE "C" NOT NULL UNIQUE
);

CREATE TABLE native_stat_values (
    source_event_id TEXT COLLATE "C" NOT NULL REFERENCES native_stat_observations(source_event_id),
    metric_id TEXT COLLATE "C" NOT NULL REFERENCES native_stat_metrics(metric_id),
    value NUMERIC NOT NULL CHECK (value >= 0 AND value <= 9007199254740991),
    PRIMARY KEY (source_event_id, metric_id)
);

CREATE INDEX native_stat_values_by_metric ON native_stat_values(metric_id, source_event_id);

CREATE FUNCTION validate_native_stat_observation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM events e WHERE e.id = NEW.source_event_id
          AND e.event_type = 'kernel.native_stats.recorded' AND e.source = 'kernel.native_stats'
          AND e.payload_json::jsonb -> 'schema_version' = '1'::jsonb
          AND (e.payload_json::jsonb ->> 'invocation_id') COLLATE "C" = NEW.invocation_id
    ) THEN
        RAISE EXCEPTION 'Native statistic observation requires its source event';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER native_stat_observation_source_guard BEFORE INSERT ON native_stat_observations
    FOR EACH ROW EXECUTE FUNCTION validate_native_stat_observation();

CREATE FUNCTION validate_native_stat_value() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM events e
        JOIN native_stat_metrics d ON d.metric_id = NEW.metric_id
        WHERE e.id = NEW.source_event_id
          AND d.numeric_kind = 'integer' AND NEW.value = trunc(NEW.value)
          AND jsonb_typeof(e.payload_json::jsonb -> 'metrics' -> NEW.metric_id) = 'number'
          AND (e.payload_json::jsonb -> 'metrics' ->> NEW.metric_id) ~ '^(0|[1-9][0-9]*)$'
          AND (e.payload_json::jsonb -> 'metrics' ->> NEW.metric_id)::numeric = NEW.value
    ) THEN
        RAISE EXCEPTION 'Native statistic value must match its source event and definition';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER native_stat_value_source_guard BEFORE INSERT ON native_stat_values
    FOR EACH ROW EXECUTE FUNCTION validate_native_stat_value();

CREATE FUNCTION reject_native_stat_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Rebuild native statistic projections from their source events';
END;
$$;

CREATE TRIGGER native_stat_observation_update_guard BEFORE UPDATE ON native_stat_observations
    FOR EACH STATEMENT EXECUTE FUNCTION reject_native_stat_update();

CREATE TRIGGER native_stat_value_update_guard BEFORE UPDATE ON native_stat_values
    FOR EACH STATEMENT EXECUTE FUNCTION reject_native_stat_update();

CREATE TABLE core_storage_history_receipts (
    receipt_id TEXT COLLATE "C" PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('anchor', 'history')),
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    payload_digest TEXT NOT NULL CHECK (payload_digest ~ '^[0-9a-f]{64}$')
);

CREATE TRIGGER core_history_receipts_append_only BEFORE UPDATE OR DELETE OR TRUNCATE
    ON core_storage_history_receipts FOR EACH STATEMENT EXECUTE FUNCTION reject_core_event_mutation();

CREATE INDEX core_history_transition_lookup ON events
    ((payload_json::jsonb->>'restore_id') COLLATE "C", sequence)
    WHERE event_type = 'kernel.storage.history_transitioned.v1';

ALTER TABLE conversation_agent_turns ADD CHECK (
    history_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
);

CREATE UNIQUE INDEX conversation_turn_one_active_idx
    ON conversation_agent_turns(conversation_id, history_id)
    WHERE state IN ('queued','running','cancellation_requested');

CREATE INDEX conversation_turn_cohort_sequence
    ON conversation_agent_turns(conversation_id, history_id, accepted_event_sequence);

CREATE FUNCTION validate_turn_history_cohort() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.history_id IS DISTINCT FROM OLD.history_id THEN
        RAISE EXCEPTION 'Turn history is immutable';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM events e WHERE e.id = NEW.accepted_event_id
          AND e.sequence = NEW.accepted_event_sequence
          AND e.event_type = 'kernel.conversation.turn.accepted'
          AND e.source = 'kernel.conversation.runtime'
          AND (e.payload_json::jsonb->>'turn_id') COLLATE "C" = NEW.turn_id
          AND (e.payload_json::jsonb->>'conversation_id') COLLATE "C" = NEW.conversation_id
          AND (CASE WHEN e.payload_json::jsonb ? 'managed'
              THEN e.payload_json::jsonb->'managed'->>'history_id'
              ELSE (SELECT history_id FROM core_storage_identity WHERE singleton = 1) END)
              COLLATE "C" = NEW.history_id
    ) THEN
        RAISE EXCEPTION 'Turn history requires its canonical acceptance';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER turn_history_cohort_guard BEFORE INSERT OR UPDATE ON conversation_agent_turns
    FOR EACH ROW EXECUTE FUNCTION validate_turn_history_cohort();

CREATE INDEX managed_pending_control_history ON events
    (event_type, ((payload_json::jsonb->>'session_id') COLLATE "C"),
     ((payload_json::jsonb->>'history_id') COLLATE "C"), sequence);

CREATE FUNCTION validate_queue_control_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.history_id IS DISTINCT FROM OLD.history_id THEN
        RAISE EXCEPTION 'Queue control history is immutable';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM events e WHERE e.id = NEW.latest_event_id
          AND e.event_type = 'kernel.conversation_inputs.control.updated'
          AND e.source = 'kernel.conversation_inputs'
          AND (e.payload_json::jsonb->>'session_id') COLLATE "C" = NEW.session_id
          AND (e.payload_json::jsonb->>'history_id') COLLATE "C" = NEW.history_id
    ) THEN
        RAISE EXCEPTION 'Queue control history requires its canonical event';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER queue_control_history_guard BEFORE INSERT OR UPDATE ON conversation_input_controls
    FOR EACH ROW EXECUTE FUNCTION validate_queue_control_history();

CREATE TABLE core_history_deletion_exclusions (
    history_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    conversation_id TEXT COLLATE "C" NOT NULL,
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    payload_digest TEXT NOT NULL CHECK (payload_digest ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (history_id, conversation_id)
);

CREATE TRIGGER core_history_deletion_exclusions_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON core_history_deletion_exclusions
    FOR EACH STATEMENT EXECUTE FUNCTION reject_core_event_mutation();

CREATE INDEX core_history_deletion_exclusions_events ON events
    ((payload_json::jsonb->>'history_id') COLLATE "C", sequence)
    WHERE event_type = 'kernel.conversation.deletion_excluded_after_restore.v1';
