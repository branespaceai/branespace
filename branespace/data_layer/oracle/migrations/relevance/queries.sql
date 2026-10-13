-- Core owns operation custody, never provider-private relevance indexes or results.
CREATE TABLE relevance_query_operations (
    operation_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id) DEFERRABLE INITIALLY DEFERRED,
    operation_nonce VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    operation_kind VARCHAR2(255 CHAR) NOT NULL CHECK (operation_kind IN ('readiness', 'query')),
    runtime_generation VARCHAR2(36 BYTE) NOT NULL,
    route_key_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(route_key_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    operation_route_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(operation_route_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    source_plugin_id VARCHAR2(255 CHAR) NOT NULL CHECK (length(source_plugin_id) BETWEEN 1 AND 255),
    authority_id VARCHAR2(511 CHAR) NOT NULL CHECK (length(authority_id) BETWEEN 3 AND 511),
    caller_plugin_id VARCHAR2(255 CHAR) NOT NULL CHECK (length(caller_plugin_id) BETWEEN 1 AND 255),
    purpose_id VARCHAR2(255 CHAR) NOT NULL CHECK (length(purpose_id) BETWEEN 1 AND 255),
    focus_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(focus_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    authority_scope_digest VARCHAR2(71 BYTE) CHECK (REGEXP_LIKE(authority_scope_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    state VARCHAR2(255 CHAR) NOT NULL CHECK (
        state IN ('prepared', 'in_flight', 'succeeded', 'failed', 'outcome_unknown', 'response_rejected')
    ),
    failure_code VARCHAR2(255 CHAR) CHECK (length(failure_code) BETWEEN 1 AND 255),
    created_at VARCHAR2(24 BYTE) NOT NULL CHECK (length(created_at) > 0),
    updated_at VARCHAR2(24 BYTE) NOT NULL CHECK (length(updated_at) > 0),
    nonce_consumed_at VARCHAR2(24 BYTE) CHECK (length(nonce_consumed_at) > 0),
    terminal_at VARCHAR2(24 BYTE) CHECK (length(terminal_at) > 0),
    focus_session_id VARCHAR2(36 BYTE),
    availability_proven NUMBER(1) DEFAULT 0 NOT NULL CHECK (availability_proven IN (0,1)) ,
    provider_plugin_id VARCHAR2(255 CHAR) CHECK (length(provider_plugin_id) BETWEEN 1 AND 255),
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
    )
,
    CHECK (
        availability_proven=0 OR (state = 'succeeded' AND operation_kind = 'query')
    )
)
/
CREATE UNIQUE INDEX relevance_query_operations_active_route_idx ON relevance_query_operations (
    CASE WHEN state IN ('prepared','in_flight') THEN route_key_digest END
)
/
CREATE INDEX relevance_query_operations_runtime_state_idx ON relevance_query_operations(runtime_generation,state)
/
