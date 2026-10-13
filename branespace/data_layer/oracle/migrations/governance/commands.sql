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
