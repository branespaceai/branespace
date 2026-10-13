-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE relevance_query_operations (
    operation_id VARCHAR(36) PRIMARY KEY,
    operation_nonce VARCHAR(36) NOT NULL UNIQUE,
    operation_kind VARCHAR(255) NOT NULL CHECK (operation_kind IN ('readiness', 'query')),
    runtime_generation VARCHAR(36) NOT NULL,
    route_key_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(route_key_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    operation_route_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(operation_route_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    source_plugin_id VARCHAR(255) NOT NULL CHECK (length(source_plugin_id) BETWEEN 1 AND 255),
    authority_id VARCHAR(511) NOT NULL CHECK (length(authority_id) BETWEEN 3 AND 511),
    caller_plugin_id VARCHAR(255) NOT NULL CHECK (length(caller_plugin_id) BETWEEN 1 AND 255),
    purpose_id VARCHAR(255) NOT NULL CHECK (length(purpose_id) BETWEEN 1 AND 255),
    focus_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(focus_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    authority_scope_digest VARCHAR(71) CHECK (REGEXP_LIKE(authority_scope_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    state VARCHAR(255) NOT NULL CHECK (
        state IN ('prepared', 'in_flight', 'succeeded', 'failed', 'outcome_unknown', 'response_rejected')
    ),
    failure_code VARCHAR(255) CHECK (length(failure_code) BETWEEN 1 AND 255),
    created_at VARCHAR(24) NOT NULL CHECK (length(created_at) > 0),
    updated_at VARCHAR(24) NOT NULL CHECK (length(updated_at) > 0),
    nonce_consumed_at VARCHAR(24) CHECK (length(nonce_consumed_at) > 0),
    terminal_at VARCHAR(24) CHECK (length(terminal_at) > 0),
    focus_session_id VARCHAR(36),
    availability_proven TINYINT DEFAULT 0 NOT NULL CHECK (availability_proven IN (0,1)),
    provider_plugin_id VARCHAR(255) CHECK (length(provider_plugin_id) BETWEEN 1 AND 255),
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX relevance_query_operations_active_route_idx ON relevance_query_operations ((CASE WHEN state IN ('prepared','in_flight') THEN route_key_digest END))
/
CREATE INDEX relevance_query_operations_runtime_state_idx ON relevance_query_operations (runtime_generation,
    state)
/
