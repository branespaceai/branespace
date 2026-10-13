CREATE TABLE relevance_query_operations (
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    operation_nonce nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_kind nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (operation_kind IN ('readiness', 'query')),
    runtime_generation nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    route_key_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(route_key_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    operation_route_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(operation_route_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    source_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((source_plugin_id)+N'#')-1) BETWEEN 1 AND 255),
    authority_id nvarchar(511) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((authority_id)+N'#')-1) BETWEEN 3 AND 511),
    caller_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((caller_plugin_id)+N'#')-1) BETWEEN 1 AND 255),
    purpose_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((purpose_id)+N'#')-1) BETWEEN 1 AND 255),
    focus_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(focus_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    authority_scope_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (REGEXP_LIKE(authority_scope_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    state nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        state IN ('prepared', 'in_flight', 'succeeded', 'failed', 'outcome_unknown', 'response_rejected')
    ),
    failure_code nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 CHECK ((LEN((failure_code)+N'#')-1) BETWEEN 1 AND 255),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((created_at)+N'#')-1) > 0),
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((updated_at)+N'#')-1) > 0),
    nonce_consumed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 CHECK ((LEN((nonce_consumed_at)+N'#')-1) > 0),
    terminal_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 CHECK ((LEN((terminal_at)+N'#')-1) > 0),
    focus_session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    availability_proven TINYINT DEFAULT 0 NOT NULL CHECK (availability_proven IN (0,1)),
    provider_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 CHECK ((LEN((provider_plugin_id)+N'#')-1) BETWEEN 1 AND 255),
    CHECK (REGEXP_LIKE(operation_id, '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', 'c')),
    CHECK (REGEXP_LIKE(operation_nonce, '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', 'c')),
    CHECK (REGEXP_LIKE(runtime_generation, '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', 'c')),
    CHECK (REGEXP_LIKE(focus_session_id, '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', 'c')),
    CHECK (
        (state = 'prepared' AND nonce_consumed_at IS NULL AND terminal_at IS NULL AND failure_code IS NULL)
        OR (state = 'in_flight' AND authority_scope_digest IS NOT NULL AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NULL AND failure_code IS NULL)
        OR (state = 'succeeded' AND authority_scope_digest IS NOT NULL AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NOT NULL AND failure_code IS NULL)
        OR (state = 'failed' AND nonce_consumed_at IS NULL AND terminal_at IS NOT NULL AND failure_code IS NOT NULL)
        OR (state = 'outcome_unknown' AND authority_scope_digest IS NOT NULL AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NOT NULL AND failure_code IS NOT NULL)
        OR (state = 'response_rejected' AND operation_kind = 'query' AND authority_scope_digest IS NOT NULL
            AND nonce_consumed_at IS NOT NULL AND terminal_at IS NOT NULL AND failure_code IS NOT NULL)
    ),
    CHECK (
        availability_proven=0 OR (state = 'succeeded' AND operation_kind = 'query')
    )
)
/
CREATE UNIQUE INDEX relevance_query_operations_u1 ON relevance_query_operations(operation_nonce)
/
CREATE UNIQUE INDEX relevance_query_operations_active_route_idx ON relevance_query_operations(route_key_digest) WHERE state IN ('prepared','in_flight')
/
CREATE INDEX relevance_query_operations_runtime_state_idx ON relevance_query_operations (runtime_generation,
    state)
/
