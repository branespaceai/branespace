-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE command_idempotency (
    storage_key BINARY(32) PRIMARY KEY,
    command_name LONGTEXT NOT NULL,
    command_origin LONGTEXT NOT NULL,
    authority_scope LONGTEXT NOT NULL,
    caller_plugin_id LONGTEXT,
    capability_name LONGTEXT,
    requested_provider_id LONGTEXT,
    profile_namespace VARCHAR(255),
    idempotency_key VARCHAR(128) NOT NULL,
    request_digest VARCHAR(71) NOT NULL
        CHECK (REGEXP_LIKE(request_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    state VARCHAR(11) NOT NULL CHECK (state IN ('in_progress', 'completed', 'failed')),
    selected_provider_id LONGTEXT,
    invocation_id LONGTEXT,
    trace_event_id LONGTEXT,
    trace_event_sequence BIGINT CHECK (trace_event_sequence > 0),
    failure_category VARCHAR(64),
    failure_reason VARCHAR(256),
    created_at VARCHAR(20) NOT NULL,
    updated_at VARCHAR(20) NOT NULL,
    expires_at VARCHAR(20) NOT NULL,
    CHECK ((trace_event_id IS NULL AND trace_event_sequence IS NULL)
        OR (trace_event_id IS NOT NULL AND trace_event_sequence IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX command_idempotency_expiry_idx ON command_idempotency (expires_at)
/
