CREATE TABLE command_idempotency (
    storage_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    command_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    command_origin nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_scope nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    caller_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    capability_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    requested_provider_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    profile_namespace nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8,
    idempotency_key nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    request_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (REGEXP_LIKE(request_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    state nvarchar(11) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('in_progress', 'completed', 'failed')),
    selected_provider_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    invocation_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    trace_event_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    trace_event_sequence BIGINT CHECK (trace_event_sequence > 0),
    failure_category nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8,
    failure_reason nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8,
    created_at nvarchar(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    updated_at nvarchar(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    expires_at nvarchar(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK ((trace_event_id IS NULL AND trace_event_sequence IS NULL)
        OR (trace_event_id IS NOT NULL AND trace_event_sequence IS NOT NULL))
)
/
CREATE INDEX command_idempotency_expiry_idx ON command_idempotency (expires_at)
/
