-- Core owns operation custody, never provider-private relevance indexes or results.
CREATE TABLE relevance_query_operations (
    operation_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id) DEFERRABLE INITIALLY DEFERRED,
    operation_nonce TEXT COLLATE "C" NOT NULL UNIQUE,
    operation_kind TEXT COLLATE "C" NOT NULL CHECK (operation_kind IN ('readiness', 'query')),
    runtime_generation TEXT COLLATE "C" NOT NULL,
    route_key_digest TEXT COLLATE "C" NOT NULL CHECK (route_key_digest ~ '^sha256:[0-9a-f]{64}$'),
    operation_route_digest TEXT COLLATE "C" NOT NULL CHECK (operation_route_digest ~ '^sha256:[0-9a-f]{64}$'),
    source_plugin_id TEXT COLLATE "C" NOT NULL CHECK (length(source_plugin_id) BETWEEN 1 AND 255),
    authority_id TEXT COLLATE "C" NOT NULL CHECK (length(authority_id) BETWEEN 3 AND 511),
    caller_plugin_id TEXT COLLATE "C" NOT NULL CHECK (length(caller_plugin_id) BETWEEN 1 AND 255),
    purpose_id TEXT COLLATE "C" NOT NULL CHECK (length(purpose_id) BETWEEN 1 AND 255),
    focus_digest TEXT COLLATE "C" NOT NULL CHECK (focus_digest ~ '^sha256:[0-9a-f]{64}$'),
    authority_scope_digest TEXT COLLATE "C" CHECK (authority_scope_digest ~ '^sha256:[0-9a-f]{64}$'),
    state TEXT COLLATE "C" NOT NULL CHECK (
        state IN ('prepared', 'in_flight', 'succeeded', 'failed', 'outcome_unknown', 'response_rejected')
    ),
    failure_code TEXT COLLATE "C" CHECK (length(failure_code) BETWEEN 1 AND 255),
    created_at TEXT COLLATE "C" NOT NULL CHECK (length(created_at) > 0),
    updated_at TEXT COLLATE "C" NOT NULL CHECK (length(updated_at) > 0),
    nonce_consumed_at TEXT COLLATE "C" CHECK (length(nonce_consumed_at) > 0),
    terminal_at TEXT COLLATE "C" CHECK (length(terminal_at) > 0),
    focus_session_id TEXT COLLATE "C",
    availability_proven BOOLEAN NOT NULL DEFAULT FALSE CHECK (
        NOT availability_proven OR (state = 'succeeded' AND operation_kind = 'query')
    ),
    provider_plugin_id TEXT COLLATE "C" CHECK (length(provider_plugin_id) BETWEEN 1 AND 255),
    CHECK (operation_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    CHECK (operation_nonce ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    CHECK (runtime_generation ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    CHECK (focus_session_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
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
);
CREATE UNIQUE INDEX relevance_query_operations_active_route_idx
    ON relevance_query_operations (route_key_digest) WHERE state IN ('prepared', 'in_flight');
CREATE INDEX relevance_query_operations_runtime_state_idx
    ON relevance_query_operations (runtime_generation, state);
CREATE INDEX events_relevance_query_history_idx
    ON events ((payload_json::jsonb->>'operation_id' COLLATE "C"), sequence)
    WHERE (event_type = 'kernel.relevance.query_operation.recorded' OR source = 'kernel.relevance.query');
