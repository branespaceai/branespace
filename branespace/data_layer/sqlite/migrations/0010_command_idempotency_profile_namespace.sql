CREATE TABLE command_idempotency_v0010 (
    command_name TEXT NOT NULL CHECK (
        typeof(command_name) = 'text'
        AND length(trim(command_name)) > 0
        AND command_name = trim(command_name)
    ),
    command_origin TEXT NOT NULL CHECK (
        typeof(command_origin) = 'text'
        AND length(trim(command_origin)) > 0
        AND command_origin = trim(command_origin)
    ),
    authority_scope TEXT NOT NULL CHECK (
        typeof(authority_scope) = 'text'
        AND length(trim(authority_scope)) > 0
        AND authority_scope = trim(authority_scope)
    ),
    profile_namespace TEXT NOT NULL DEFAULT '' CHECK (
        profile_namespace = ''
        OR (
            typeof(profile_namespace) = 'text'
            AND length(CAST(profile_namespace AS BLOB)) <= 255
            AND instr(profile_namespace, char(0)) = 0
            AND substr(profile_namespace, 1, 1) GLOB '[abcdefghijklmnopqrstuvwxyz]'
            AND profile_namespace NOT GLOB '*[^abcdefghijklmnopqrstuvwxyz0123456789_.]*'
            AND profile_namespace NOT GLOB '*..*'
            AND substr(profile_namespace, -1, 1) != '.'
            AND profile_namespace NOT GLOB '*.[^abcdefghijklmnopqrstuvwxyz]*'
        )
    ),
    caller_plugin_id TEXT NOT NULL DEFAULT '' CHECK (
        caller_plugin_id = ''
        OR (
            typeof(caller_plugin_id) = 'text'
            AND length(trim(caller_plugin_id)) > 0
            AND caller_plugin_id = trim(caller_plugin_id)
        )
    ),
    capability_name TEXT NOT NULL DEFAULT '' CHECK (
        capability_name = ''
        OR (
            typeof(capability_name) = 'text'
            AND length(trim(capability_name)) > 0
            AND capability_name = trim(capability_name)
        )
    ),
    requested_provider_id TEXT NOT NULL DEFAULT '' CHECK (
        requested_provider_id = ''
        OR (
            typeof(requested_provider_id) = 'text'
            AND length(trim(requested_provider_id)) > 0
            AND requested_provider_id = trim(requested_provider_id)
        )
    ),
    idempotency_key TEXT NOT NULL CHECK (
        typeof(idempotency_key) = 'text'
        AND length(trim(idempotency_key)) > 0
        AND idempotency_key = trim(idempotency_key)
        AND length(idempotency_key) <= 128
    ),
    request_digest TEXT NOT NULL CHECK (
        typeof(request_digest) = 'text'
        AND length(request_digest) = 71
        AND substr(request_digest, 1, 7) = 'sha256:'
        AND substr(request_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    state TEXT NOT NULL CHECK (
        state IN ('in_progress', 'completed', 'failed')
    ),
    selected_provider_id TEXT NOT NULL DEFAULT '' CHECK (
        selected_provider_id = ''
        OR (
            typeof(selected_provider_id) = 'text'
            AND length(trim(selected_provider_id)) > 0
            AND selected_provider_id = trim(selected_provider_id)
        )
    ),
    invocation_id TEXT NOT NULL DEFAULT '' CHECK (
        invocation_id = ''
        OR (
            typeof(invocation_id) = 'text'
            AND length(trim(invocation_id)) > 0
            AND invocation_id = trim(invocation_id)
        )
    ),
    trace_event_id TEXT NOT NULL DEFAULT '' CHECK (
        trace_event_id = ''
        OR (
            typeof(trace_event_id) = 'text'
            AND length(trim(trace_event_id)) > 0
            AND trace_event_id = trim(trace_event_id)
        )
    ),
    trace_event_sequence CHECK (
        trace_event_sequence IS NULL
        OR (
            typeof(trace_event_sequence) = 'integer'
            AND trace_event_sequence > 0
        )
    ),
    failure_category TEXT NOT NULL DEFAULT '' CHECK (
        failure_category = ''
        OR (
            typeof(failure_category) = 'text'
            AND length(trim(failure_category)) > 0
            AND failure_category = trim(failure_category)
            AND length(failure_category) <= 64
            AND substr(failure_category, 1, 1) GLOB '[abcdefghijklmnopqrstuvwxyz0123456789]'
            AND failure_category NOT GLOB '*[^abcdefghijklmnopqrstuvwxyz0123456789._-]*'
            AND failure_category GLOB '*[abcdefghijklmnopqrstuvwxyz]*'
        )
    ),
    failure_reason TEXT NOT NULL DEFAULT '' CHECK (
        failure_reason = ''
        OR (
            typeof(failure_reason) = 'text'
            AND length(trim(failure_reason)) > 0
            AND failure_reason = trim(failure_reason)
            AND length(failure_reason) <= 256
            AND substr(failure_reason, 1, 1) GLOB '[abcdefghijklmnopqrstuvwxyz0123456789]'
            AND failure_reason NOT GLOB '*[^abcdefghijklmnopqrstuvwxyz0123456789._-]*'
            AND failure_reason GLOB '*[abcdefghijklmnopqrstuvwxyz]*'
        )
    ),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND length(trim(created_at)) > 0
        AND created_at = trim(created_at)
    ),
    updated_at TEXT NOT NULL CHECK (
        typeof(updated_at) = 'text'
        AND length(trim(updated_at)) > 0
        AND updated_at = trim(updated_at)
    ),
    expires_at TEXT NOT NULL CHECK (
        typeof(expires_at) = 'text'
        AND length(trim(expires_at)) > 0
        AND expires_at = trim(expires_at)
    ),
    CHECK ((trace_event_id = '') = (trace_event_sequence IS NULL)),
    PRIMARY KEY (
        command_name,
        command_origin,
        authority_scope,
        profile_namespace,
        caller_plugin_id,
        capability_name,
        requested_provider_id,
        idempotency_key
    )
);

INSERT INTO command_idempotency_v0010 (
    command_name,
    command_origin,
    authority_scope,
    profile_namespace,
    caller_plugin_id,
    capability_name,
    requested_provider_id,
    idempotency_key,
    request_digest,
    state,
    selected_provider_id,
    invocation_id,
    trace_event_id,
    trace_event_sequence,
    failure_category,
    failure_reason,
    created_at,
    updated_at,
    expires_at
)
SELECT
    command_name,
    command_origin,
    authority_scope,
    '',
    caller_plugin_id,
    capability_name,
    requested_provider_id,
    idempotency_key,
    request_digest,
    state,
    selected_provider_id,
    invocation_id,
    trace_event_id,
    trace_event_sequence,
    failure_category,
    failure_reason,
    created_at,
    updated_at,
    expires_at
FROM command_idempotency;

DROP TABLE command_idempotency;

ALTER TABLE command_idempotency_v0010 RENAME TO command_idempotency;

CREATE INDEX command_idempotency_expires_at_idx
ON command_idempotency (expires_at);

CREATE INDEX command_idempotency_state_updated_at_idx
ON command_idempotency (state, updated_at);
