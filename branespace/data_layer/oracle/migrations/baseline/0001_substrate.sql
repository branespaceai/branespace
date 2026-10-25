-- Initial native substrate slice. Slash-only lines delimit Oracle statements.
-- No startup factory currently admits this incomplete Core schema.
CREATE TABLE core_write_serialization (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton = 1),
    event_head NUMBER(19) NOT NULL CHECK (event_head BETWEEN 0 AND 9223372036854775807)
)
/
INSERT INTO core_write_serialization VALUES (1, 0)
/
CREATE TABLE events (
    sequence NUMBER(19) PRIMARY KEY CHECK (sequence BETWEEN 1 AND 9223372036854775807),
    id VARCHAR2(512 CHAR) NOT NULL UNIQUE CHECK (id = TRIM(id)),
    event_type VARCHAR2(512 CHAR) NOT NULL CHECK (event_type = TRIM(event_type)),
    actor_id VARCHAR2(512 CHAR) CHECK (actor_id = TRIM(actor_id)),
    source VARCHAR2(512 CHAR) NOT NULL CHECK (source = TRIM(source)),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT),
    created_at VARCHAR2(24 CHAR) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
CREATE INDEX events_event_type_idx ON events(event_type)
/
CREATE TRIGGER events_order_insert BEFORE INSERT ON events FOR EACH ROW
BEGIN
    UPDATE core_write_serialization SET event_head = event_head + 1
        WHERE singleton = 1 RETURNING event_head INTO :NEW.sequence;
    IF SQL%ROWCOUNT != 1 THEN
        RAISE_APPLICATION_ERROR(-20001, 'Core event ordering is unavailable');
    END IF;
END;
/
CREATE TRIGGER events_append_only BEFORE UPDATE OR DELETE ON events
BEGIN
    RAISE_APPLICATION_ERROR(-20002, 'Events are append-only');
END;
/
CREATE TABLE branes (
    id VARCHAR2(512 CHAR) PRIMARY KEY CHECK (id = TRIM(id)),
    brane_type VARCHAR2(512 CHAR) NOT NULL CHECK (brane_type = TRIM(brane_type)),
    source_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES events(id),
    created_at VARCHAR2(24 CHAR) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
CREATE INDEX branes_type_created_idx ON branes(brane_type, created_at)
/
CREATE TABLE relations (
    id VARCHAR2(512 CHAR) PRIMARY KEY,
    relation_type VARCHAR2(512 CHAR) NOT NULL,
    source_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES events(id),
    created_at VARCHAR2(24 CHAR) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    weight BINARY_DOUBLE DEFAULT 1 NOT NULL CHECK (weight >= 0 AND weight < BINARY_DOUBLE_INFINITY),
    schema_version NUMBER(19) DEFAULT 1 NOT NULL CHECK (schema_version > 0)
)
/
CREATE TABLE relation_participants (
    relation_id VARCHAR2(512 CHAR) NOT NULL REFERENCES relations(id) ON DELETE CASCADE,
    position NUMBER(19) NOT NULL CHECK (position > 0),
    role VARCHAR2(512 CHAR) NOT NULL,
    target_type VARCHAR2(24 CHAR) NOT NULL CHECK (target_type IN (
        'brane', 'event', 'job', 'run', 'move', 'object', 'plugin', 'capability', 'policy', 'device'
    )),
    target_id VARCHAR2(512 CHAR) NOT NULL,
    PRIMARY KEY (relation_id, position),
    UNIQUE (relation_id, target_type, target_id)
)
/
CREATE INDEX relation_participants_target_idx ON relation_participants(target_type, target_id)
/
CREATE TRIGGER relation_participant_brane BEFORE INSERT OR UPDATE ON relation_participants
FOR EACH ROW
DECLARE present NUMBER;
BEGIN
    IF :NEW.target_type = 'brane' THEN
        SELECT COUNT(*) INTO present FROM branes WHERE id = :NEW.target_id;
        IF present != 1 THEN
            RAISE_APPLICATION_ERROR(-20003, 'Brane participant target is unavailable');
        END IF;
    END IF;
END;
/
-- Receipt fields have independent columns. Only the lookup index is a digest;
-- the adapter verifies the complete logical identity on every lookup and CAS.
CREATE TABLE command_idempotency (
    storage_key RAW(32) PRIMARY KEY,
    command_name CLOB NOT NULL,
    command_origin CLOB NOT NULL,
    authority_scope CLOB NOT NULL,
    caller_plugin_id CLOB,
    capability_name CLOB,
    requested_provider_id CLOB,
    profile_namespace VARCHAR2(255 BYTE),
    idempotency_key VARCHAR2(128 CHAR) NOT NULL,
    request_digest VARCHAR2(71 BYTE) NOT NULL
        CHECK (REGEXP_LIKE(request_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    state VARCHAR2(11 BYTE) NOT NULL CHECK (state IN ('in_progress', 'completed', 'failed')),
    selected_provider_id CLOB,
    invocation_id CLOB,
    trace_event_id CLOB,
    trace_event_sequence NUMBER(19) CHECK (trace_event_sequence > 0),
    failure_category VARCHAR2(64 BYTE),
    failure_reason VARCHAR2(256 BYTE),
    created_at VARCHAR2(20 BYTE) NOT NULL,
    updated_at VARCHAR2(20 BYTE) NOT NULL,
    expires_at VARCHAR2(20 BYTE) NOT NULL,
    CHECK ((trace_event_id IS NULL AND trace_event_sequence IS NULL)
        OR (trace_event_id IS NOT NULL AND trace_event_sequence IS NOT NULL))
)
/
CREATE INDEX command_idempotency_expiry_idx ON command_idempotency(expires_at)
/
-- Canonical identity/history projections; this is not a complete startup schema.
CREATE TABLE core_storage_identity (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    store_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    history_id VARCHAR2(36 CHAR) NOT NULL UNIQUE,
    initialization_id VARCHAR2(36 CHAR) NOT NULL UNIQUE,
    bootstrap_digest VARCHAR2(64 BYTE) NOT NULL,
    source_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id)
)
/
CREATE TRIGGER core_identity_append_only BEFORE UPDATE OR DELETE ON core_storage_identity
BEGIN
    RAISE_APPLICATION_ERROR(-20004, 'Core identity is immutable');
END;
/
CREATE TABLE core_storage_history_receipts (
    receipt_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES branes(id),
    kind VARCHAR2(7 BYTE) NOT NULL CHECK (kind IN ('anchor', 'history')),
    source_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    payload_digest VARCHAR2(64 BYTE) NOT NULL
)
/
CREATE TRIGGER core_history_append_only BEFORE UPDATE OR DELETE ON core_storage_history_receipts
BEGIN
    RAISE_APPLICATION_ERROR(-20005, 'Core history receipts are immutable');
END;
/
CREATE TABLE core_history_deletion_exclusions (
    history_id VARCHAR2(36 CHAR) NOT NULL REFERENCES branes(id),
    conversation_id VARCHAR2(36 CHAR) NOT NULL,
    source_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    payload_digest VARCHAR2(64 BYTE) NOT NULL,
    PRIMARY KEY (history_id, conversation_id)
)
/
CREATE TRIGGER core_exclusions_append_only BEFORE UPDATE OR DELETE ON core_history_deletion_exclusions
BEGIN
    RAISE_APPLICATION_ERROR(-20006, 'Core deletion exclusions are immutable');
END;
/
CREATE TABLE local_identity_bindings (
    local_binding VARCHAR2(19 BYTE) PRIMARY KEY CHECK (local_binding='local.node.operator'),
    principal_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    private_space_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    ownership_relation_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES relations(id),
    source_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    CHECK (principal_id <> private_space_id)
)
/
CREATE TABLE resource_ownerships (
    resource_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES branes(id),
    principal_id VARCHAR2(36 CHAR) NOT NULL REFERENCES branes(id),
    private_space_id VARCHAR2(36 CHAR) NOT NULL REFERENCES branes(id),
    ownership_relation_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES relations(id),
    source_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    CHECK (resource_id <> principal_id AND resource_id <> private_space_id),
    CHECK (principal_id <> private_space_id)
)
/
CREATE INDEX resource_ownerships_scope_idx
    ON resource_ownerships(principal_id, private_space_id, resource_id)
/
CREATE TABLE managed_memberships (
    context_id VARCHAR2(255 CHAR) NOT NULL,
    principal_id VARCHAR2(36 CHAR) NOT NULL REFERENCES branes(id),
    private_space_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    ownership_relation_id VARCHAR2(36 CHAR) NOT NULL REFERENCES relations(id),
    binding_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    state VARCHAR2(7 BYTE) NOT NULL CHECK (state IN ('active','revoked')),
    revision NUMBER(19) NOT NULL CHECK (revision >= 1),
    source_event_id VARCHAR2(36 CHAR) NOT NULL REFERENCES events(id),
    PRIMARY KEY (context_id, principal_id),
    CHECK (principal_id <> private_space_id)
)
/
CREATE TABLE managed_identity_bindings (
    binding_key RAW(32) PRIMARY KEY,
    context_id VARCHAR2(255 CHAR) NOT NULL,
    issuer CLOB NOT NULL,
    subject VARCHAR2(255 CHAR) NOT NULL,
    principal_id VARCHAR2(36 CHAR) NOT NULL,
    source_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    FOREIGN KEY (context_id, principal_id) REFERENCES managed_memberships(context_id, principal_id)
)
/
-- Settings and credential references only; no credential values.
CREATE TABLE connections (
    connection_id VARCHAR2(37 BYTE) PRIMARY KEY,
    display_name CLOB NOT NULL,
    connection_type_id CLOB NOT NULL,
    declaring_plugin_id CLOB NOT NULL,
    connection_type_digest VARCHAR2(71 BYTE) NOT NULL,
    settings_json CLOB NOT NULL CHECK (settings_json IS JSON STRICT),
    secret_refs_json CLOB NOT NULL CHECK (secret_refs_json IS JSON STRICT),
    status VARCHAR2(8 BYTE) NOT NULL CHECK (status IN ('active', 'disabled', 'deleted')),
    created_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    updated_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    disabled_at VARCHAR2(24 BYTE),
    deleted_at VARCHAR2(24 BYTE),
    CHECK (
        (status='active' AND disabled_at IS NULL AND deleted_at IS NULL)
        OR (status='disabled' AND disabled_at IS NOT NULL AND deleted_at IS NULL)
        OR (status='deleted' AND deleted_at IS NOT NULL)
    )
)
/
CREATE TABLE connection_defaults (
    type_key RAW(32) PRIMARY KEY,
    connection_type_id CLOB NOT NULL,
    connection_id VARCHAR2(37 BYTE) NOT NULL REFERENCES connections(connection_id),
    set_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
-- Kernel-owned capability permission projections; canonical facts remain in events.
CREATE TABLE permission_grants (
    coordinate_key RAW(32) PRIMARY KEY,
    caller_key RAW(32) NOT NULL,
    capability_key RAW(32) NOT NULL,
    scope_key RAW(32) NOT NULL,
    caller_plugin_id CLOB NOT NULL,
    capability_name CLOB NOT NULL,
    risk_class VARCHAR2(32 BYTE) NOT NULL CHECK (risk_class IN
        ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    granted_by CLOB,
    granted_at VARCHAR2(24 BYTE) NOT NULL,
    status VARCHAR2(7 BYTE) NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_by CLOB,
    revoked_at VARCHAR2(24 BYTE),
    CHECK ((status='active' AND revoked_by IS NULL AND revoked_at IS NULL)
        OR (status='revoked' AND revoked_at IS NOT NULL))
)
/
CREATE INDEX permission_grants_caller_idx ON permission_grants (caller_key, status)
/
CREATE INDEX permission_grants_capability_idx ON permission_grants (capability_key, status)
/
CREATE INDEX permission_grants_scope_idx ON permission_grants (scope_key, status)
/
CREATE TABLE scoped_permission_grants (
    coordinate_key RAW(32) PRIMARY KEY,
    caller_key RAW(32) NOT NULL,
    capability_key RAW(32) NOT NULL,
    scope_key RAW(32) NOT NULL,
    caller_plugin_id CLOB NOT NULL,
    capability_name CLOB NOT NULL,
    risk_class VARCHAR2(32 BYTE) NOT NULL CHECK (risk_class IN
        ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    authority_scope_schema_id CLOB NOT NULL,
    authority_scope_digest VARCHAR2(71 BYTE) NOT NULL,
    authority_scope_json CLOB NOT NULL CHECK (authority_scope_json IS JSON STRICT),
    granted_by CLOB,
    granted_at VARCHAR2(24 BYTE) NOT NULL,
    status VARCHAR2(7 BYTE) NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_by CLOB,
    revoked_at VARCHAR2(24 BYTE),
    CHECK ((status='active' AND revoked_by IS NULL AND revoked_at IS NULL)
        OR (status='revoked' AND revoked_at IS NOT NULL))
)
/
CREATE INDEX scoped_permission_grants_caller_idx ON scoped_permission_grants (caller_key, status)
/
CREATE INDEX scoped_permission_grants_capability_idx ON scoped_permission_grants (capability_key, status)
/
CREATE INDEX scoped_permission_grants_scope_idx ON scoped_permission_grants (scope_key, status)
/
CREATE TABLE jobs (
    id VARCHAR2(36 BYTE) PRIMARY KEY,
    job_type CLOB NOT NULL,
    job_type_key RAW(32) NOT NULL,
    state VARCHAR2(9 BYTE) NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT),
    created_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    updated_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
CREATE INDEX jobs_created_idx ON jobs(created_at, id)
/
CREATE INDEX jobs_type_created_idx ON jobs(job_type_key, created_at, id)
/
CREATE TABLE runs (
    id VARCHAR2(36 BYTE) PRIMARY KEY,
    job_id VARCHAR2(36 BYTE) NOT NULL REFERENCES jobs(id),
    state VARCHAR2(9 BYTE) NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    created_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    updated_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
CREATE INDEX runs_job_created_idx ON runs(job_id, created_at, id)
/
CREATE TABLE moves (
    id VARCHAR2(36 BYTE) PRIMARY KEY,
    run_id VARCHAR2(36 BYTE) NOT NULL REFERENCES runs(id),
    sequence NUMBER(19) NOT NULL CHECK (sequence BETWEEN 1 AND 9223372036854775807),
    move_type CLOB NOT NULL,
    state VARCHAR2(9 BYTE) NOT NULL CHECK (state IN ('pending','running','completed','failed','skipped')),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT),
    created_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    updated_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    UNIQUE (run_id, sequence)
)
/
CREATE TABLE plugin_lifecycle (
    plugin_key RAW(32) PRIMARY KEY,
    plugin_id CLOB NOT NULL,
    name CLOB NOT NULL,
    version CLOB NOT NULL,
    source_root CLOB NOT NULL,
    manifest_path CLOB NOT NULL,
    state VARCHAR2(9 BYTE) NOT NULL CHECK (state IN ('installed','enabled','disabled')),
    installed_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    updated_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
CREATE TABLE settings (
    coordinate_key RAW(32) PRIMARY KEY,
    scope_key RAW(32) NOT NULL,
    document_key RAW(32) NOT NULL,
    scope_type CLOB NOT NULL,
    scope_id CLOB NOT NULL,
    setting_key CLOB NOT NULL,
    value_json CLOB NOT NULL CHECK (value_json IS JSON STRICT),
    created_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    updated_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
CREATE INDEX settings_scope_idx ON settings(scope_key)
/
CREATE INDEX settings_document_idx ON settings(document_key)
/
