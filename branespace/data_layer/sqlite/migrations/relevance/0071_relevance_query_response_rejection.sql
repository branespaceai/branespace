-- Preserve historical custody verbatim. Known response rejection and availability
-- proof are new owner facts; neither is inferred for an old operation.
CREATE TABLE relevance_query_operations_0071 (
    operation_id TEXT PRIMARY KEY CHECK (
        length(operation_id) = 36 AND operation_id = lower(operation_id)
    ),
    operation_nonce TEXT NOT NULL UNIQUE CHECK (
        length(operation_nonce) = 36 AND operation_nonce = lower(operation_nonce)
    ),
    operation_kind TEXT NOT NULL CHECK (
        operation_kind IN ('readiness', 'query')
    ),
    runtime_generation TEXT NOT NULL CHECK (
        length(runtime_generation) = 36 AND runtime_generation = lower(runtime_generation)
    ),
    route_key_digest TEXT NOT NULL CHECK (
        length(route_key_digest) = 71 AND substr(route_key_digest, 1, 7) = 'sha256:'
    ),
    operation_route_digest TEXT NOT NULL CHECK (
        length(operation_route_digest) = 71
        AND substr(operation_route_digest, 1, 7) = 'sha256:'
    ),
    source_plugin_id TEXT NOT NULL CHECK (
        length(source_plugin_id) BETWEEN 1 AND 255
    ),
    authority_id TEXT NOT NULL CHECK (
        length(authority_id) BETWEEN 3 AND 511 AND instr(authority_id, '/') > 1
    ),
    caller_plugin_id TEXT NOT NULL CHECK (
        length(caller_plugin_id) BETWEEN 1 AND 255
    ),
    purpose_id TEXT NOT NULL CHECK (length(purpose_id) BETWEEN 1 AND 255),
    focus_digest TEXT NOT NULL CHECK (
        length(focus_digest) = 71 AND substr(focus_digest, 1, 7) = 'sha256:'
    ),
    authority_scope_digest TEXT CHECK (
        authority_scope_digest IS NULL
        OR (
            length(authority_scope_digest) = 71
            AND substr(authority_scope_digest, 1, 7) = 'sha256:'
        )
    ),
    state TEXT NOT NULL CHECK (
        state IN ('prepared', 'in_flight', 'succeeded', 'failed', 'outcome_unknown',
                  'response_rejected')
    ),
    failure_code TEXT CHECK (
        failure_code IS NULL OR length(failure_code) BETWEEN 1 AND 255
    ),
    created_at TEXT NOT NULL CHECK (length(created_at) > 0),
    updated_at TEXT NOT NULL CHECK (length(updated_at) > 0),
    nonce_consumed_at TEXT CHECK (
        nonce_consumed_at IS NULL OR length(nonce_consumed_at) > 0
    ),
    terminal_at TEXT CHECK (terminal_at IS NULL OR length(terminal_at) > 0),
    focus_session_id TEXT CHECK (
        focus_session_id IS NULL OR (
            length(focus_session_id) = 36
            AND focus_session_id = lower(focus_session_id)
            AND substr(focus_session_id, 9, 1) = '-'
            AND substr(focus_session_id, 14, 1) = '-'
            AND substr(focus_session_id, 19, 1) = '-'
            AND substr(focus_session_id, 24, 1) = '-'
            AND length(replace(focus_session_id, '-', '')) = 32
            AND replace(focus_session_id, '-', '') NOT GLOB '*[^0-9a-f]*'
            AND substr(focus_session_id, 15, 1) = '4'
            AND substr(focus_session_id, 20, 1) IN ('8','9','a','b')
        )
    ),
    availability_proven INTEGER NOT NULL DEFAULT 0 CHECK (
        availability_proven IN (0,1)
        AND (availability_proven = 0 OR (state = 'succeeded' AND operation_kind = 'query'))
    ),
    CHECK (
        (state = 'prepared'
            AND nonce_consumed_at IS NULL
            AND terminal_at IS NULL
            AND failure_code IS NULL)
        OR
        (state = 'in_flight'
            AND authority_scope_digest IS NOT NULL
            AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NULL
            AND failure_code IS NULL)
        OR
        (state = 'succeeded'
            AND authority_scope_digest IS NOT NULL
            AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NOT NULL
            AND failure_code IS NULL)
        OR
        (state = 'failed'
            AND nonce_consumed_at IS NULL
            AND terminal_at IS NOT NULL
            AND failure_code IS NOT NULL)
        OR
        (state = 'outcome_unknown'
            AND authority_scope_digest IS NOT NULL
            AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NOT NULL
            AND failure_code IS NOT NULL)
        OR
        (state = 'response_rejected'
            AND operation_kind = 'query'
            AND authority_scope_digest IS NOT NULL
            AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NOT NULL
            AND failure_code IS NOT NULL)
    )
);

INSERT INTO relevance_query_operations_0071 (
    operation_id, operation_nonce, operation_kind, runtime_generation, route_key_digest,
    operation_route_digest, source_plugin_id, authority_id, caller_plugin_id,
    purpose_id, focus_digest, authority_scope_digest, state, failure_code,
    created_at, updated_at, nonce_consumed_at, terminal_at, focus_session_id, availability_proven
)
SELECT operation_id, operation_nonce, operation_kind, runtime_generation, route_key_digest,
       operation_route_digest, source_plugin_id, authority_id, caller_plugin_id,
       purpose_id, focus_digest, authority_scope_digest, state, failure_code,
       created_at, updated_at, nonce_consumed_at, terminal_at, NULL, 0
FROM relevance_query_operations;

DROP TABLE relevance_query_operations;
ALTER TABLE relevance_query_operations_0071 RENAME TO relevance_query_operations;

CREATE UNIQUE INDEX relevance_query_operations_active_route_idx
ON relevance_query_operations (route_key_digest)
WHERE state IN ('prepared', 'in_flight');

CREATE INDEX relevance_query_operations_runtime_state_idx
ON relevance_query_operations (runtime_generation, state);
