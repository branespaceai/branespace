-- A bounded R&D schema. Not the full Core schema and not generally selectable.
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
