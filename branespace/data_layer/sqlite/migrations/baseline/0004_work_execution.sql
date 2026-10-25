-- Fresh-install baseline: work execution.
-- Definitions preserve the completed private pre-release schema.

CREATE TABLE agent_run_sequential_delegations (
    schema_id TEXT NOT NULL CHECK (schema_id = 'computer.execute.run_delegation.v1'),
    schema_version INTEGER NOT NULL CHECK (schema_version = 1),
    delegation_id TEXT NOT NULL PRIMARY KEY CHECK (
        length(delegation_id) = 36
        AND delegation_id = lower(delegation_id)
    ),
    challenge_id TEXT NOT NULL UNIQUE CHECK (
        length(challenge_id) = 36
        AND challenge_id = lower(challenge_id)
    ),
    invocation_id TEXT NOT NULL UNIQUE CHECK (
        length(invocation_id) = 36
        AND invocation_id = lower(invocation_id)
    ),
    job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id),
    run_id TEXT NOT NULL UNIQUE REFERENCES runs(id),
    delegation_scope_json TEXT NOT NULL CHECK (
        json_valid(delegation_scope_json)
        AND json_type(delegation_scope_json) = 'object'
        AND json_remove(
            delegation_scope_json,
            '$.schema_id', '$.schema_version', '$.delegation_id',
            '$.actor_id', '$.command_origin', '$.authority_scope',
            '$.challenge_id', '$.invocation_id', '$.job_id', '$.run_id',
            '$.execution_profile', '$.agent_binding_digest',
            '$.computer_binding_digest', '$.physical_resource_lock_id',
            '$.principal_digest', '$.policy_digest', '$.limits_digest',
            '$.predicate_count', '$.plan_commitment', '$.computer_output_flow_id',
            '$.allowance_total', '$.concurrency', '$.issued_at', '$.approved_at',
            '$.consumed_at', '$.expires_at', '$.remote_channel'
        ) = '{}'
        AND json_extract(delegation_scope_json, '$.schema_id')
            IN ('computer.execute.run_delegation_scope.v1', 'computer.execute.remote_channel.run_scope.v1')
        AND json_extract(delegation_scope_json, '$.schema_version') = 1
        AND json_extract(delegation_scope_json, '$.delegation_id') = delegation_id
        AND json_extract(delegation_scope_json, '$.challenge_id') = challenge_id
        AND json_extract(delegation_scope_json, '$.invocation_id') = invocation_id
        AND json_extract(delegation_scope_json, '$.job_id') = job_id
        AND json_extract(delegation_scope_json, '$.run_id') = run_id
        AND (
            (json_extract(delegation_scope_json, '$.schema_id') = 'computer.execute.run_delegation_scope.v1'
                AND json_extract(delegation_scope_json, '$.actor_id') = 'local.node.operator'
                AND json_extract(delegation_scope_json, '$.command_origin') IN ('local.cli', 'local.http')
                AND json_type(delegation_scope_json, '$.remote_channel') IS NULL)
            OR (json_extract(delegation_scope_json, '$.schema_id') = 'computer.execute.remote_channel.run_scope.v1'
                AND json_extract(delegation_scope_json, '$.command_origin') = 'remote.channel'
                AND json_type(delegation_scope_json, '$.remote_channel') IS 'object'
                AND length(json_extract(delegation_scope_json, '$.actor_id')) = 79
                AND substr(json_extract(delegation_scope_json, '$.actor_id'), 1, 15) = 'remote.channel:'
                AND substr(json_extract(delegation_scope_json, '$.actor_id'), 16) NOT GLOB '*[^0123456789abcdef]*')
        )
        AND json_type(delegation_scope_json, '$.authority_scope') = 'text'
        AND length(json_extract(delegation_scope_json, '$.authority_scope')) BETWEEN 1 AND 8192
        AND json_extract(delegation_scope_json, '$.execution_profile') IN (
            'agent.run.sequential.trusted_host.v1',
            'agent.run.sequential.contextual_trusted_host.v1',
            'agent.run.sequential.conversation_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_trusted_host.v1',
            'agent.run.sequential.conversation_tools_trusted_host.v2',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v2',
            'agent.run.sequential.conversation_tools_trusted_host.v3',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v3',
            'agent.run.sequential.conversation_tools_trusted_host.v4',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v4',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v5',
            'agent.run.sequential.conversation_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4'
        )
        AND json_extract(delegation_scope_json, '$.computer_output_flow_id')
            = 'computer.output_to_agent_bound_model_and_local_operator.v1'
        AND json_type(delegation_scope_json, '$.predicate_count') = 'integer'
        AND json_extract(delegation_scope_json, '$.predicate_count') BETWEEN 1 AND 16
        AND json_type(delegation_scope_json, '$.allowance_total') = 'integer'
        AND json_extract(delegation_scope_json, '$.allowance_total') BETWEEN 1 AND 9007199254740991
        AND json_extract(delegation_scope_json, '$.concurrency') = 1
        AND length(json_extract(delegation_scope_json, '$.plan_commitment')) = 76
        AND substr(json_extract(delegation_scope_json, '$.plan_commitment'), 1, 12)
            = 'hmac-sha256:'
        AND substr(json_extract(delegation_scope_json, '$.plan_commitment'), 13)
            NOT GLOB '*[^0-9a-f]*'
        AND length(json_extract(delegation_scope_json, '$.agent_binding_digest')) = 71
        AND length(json_extract(delegation_scope_json, '$.computer_binding_digest')) = 71
        AND length(json_extract(delegation_scope_json, '$.physical_resource_lock_id')) = 71
        AND length(json_extract(delegation_scope_json, '$.principal_digest')) = 71
        AND length(json_extract(delegation_scope_json, '$.policy_digest')) = 71
        AND length(json_extract(delegation_scope_json, '$.limits_digest')) = 71
        AND json_extract(delegation_scope_json, '$.issued_at')
            <= json_extract(delegation_scope_json, '$.approved_at')
        AND json_extract(delegation_scope_json, '$.approved_at')
            <= json_extract(delegation_scope_json, '$.consumed_at')
        AND json_extract(delegation_scope_json, '$.consumed_at')
            < json_extract(delegation_scope_json, '$.expires_at')
        AND unixepoch(json_extract(delegation_scope_json, '$.expires_at'))
            - unixepoch(json_extract(delegation_scope_json, '$.consumed_at'))
            BETWEEN 1 AND 9007199254740991
    ),
    delegation_scope_digest TEXT NOT NULL CHECK (
        length(delegation_scope_digest) = 71
        AND substr(delegation_scope_digest, 1, 7) = 'sha256:'
        AND substr(delegation_scope_digest, 8) NOT GLOB '*[^0-9a-f]*'
    ),
    state TEXT NOT NULL CHECK (
        state IN ('active', 'exhausted', 'expired', 'revoked', 'closed', 'quarantined')
    ),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision > 0),
    allowance_reserved INTEGER NOT NULL CHECK (
        typeof(allowance_reserved) = 'integer'
        AND allowance_reserved >= 0
        AND allowance_reserved <= json_extract(delegation_scope_json, '$.allowance_total')
    ),
    next_allowance_ordinal INTEGER NOT NULL CHECK (
        typeof(next_allowance_ordinal) = 'integer'
        AND next_allowance_ordinal = allowance_reserved + 1
    ),
    active_operation_id TEXT CHECK (
        active_operation_id IS NULL
        OR (length(active_operation_id) = 36 AND active_operation_id = lower(active_operation_id))
    ),
    state_changed_at TEXT NOT NULL CHECK (
        length(state_changed_at) = 20
        AND unixepoch(state_changed_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', state_changed_at) = state_changed_at
        AND state_changed_at >= json_extract(delegation_scope_json, '$.consumed_at')
    ),
    terminal_at TEXT CHECK (
        terminal_at IS NULL
        OR (
            length(terminal_at) = 20
            AND unixepoch(terminal_at) IS NOT NULL
            AND strftime('%Y-%m-%dT%H:%M:%SZ', terminal_at) = terminal_at
        )
    ),
    terminal_reason TEXT CHECK (
        terminal_reason IS NULL
        OR terminal_reason IN (
            'run_completed', 'run_failed', 'run_cancelled', 'computer_outcome_unknown'
        )
    ),
    CHECK (
        (state = 'active' AND allowance_reserved < json_extract(
            delegation_scope_json, '$.allowance_total'
        ))
        OR (state = 'exhausted' AND allowance_reserved = json_extract(
            delegation_scope_json, '$.allowance_total'
        ))
        OR (state = 'expired' AND allowance_reserved < json_extract(
            delegation_scope_json, '$.allowance_total'
        ))
        OR state IN ('revoked', 'closed', 'quarantined')
    ),
    CHECK (
        (
            state IN ('active', 'exhausted', 'expired', 'revoked')
            AND terminal_at IS NULL
            AND terminal_reason IS NULL
        )
        OR (
            state = 'closed'
            AND active_operation_id IS NULL
            AND terminal_at = state_changed_at
            AND terminal_reason IN ('run_completed', 'run_failed', 'run_cancelled')
        )
        OR (
            state = 'quarantined'
            AND active_operation_id IS NOT NULL
            AND terminal_at = state_changed_at
            AND terminal_reason = 'computer_outcome_unknown'
        )
    )
);

CREATE INDEX agent_run_sequential_delegations_state_idx
ON agent_run_sequential_delegations (state, state_changed_at, delegation_id);

CREATE TRIGGER agent_run_sequential_delegations_delete_forbidden
BEFORE DELETE ON agent_run_sequential_delegations
BEGIN
    SELECT RAISE(ABORT, 'sequential delegation records are durable');
END;

CREATE TRIGGER agent_run_sequential_delegations_insert_coherence
BEFORE INSERT ON agent_run_sequential_delegations
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM jobs
        JOIN runs ON runs.job_id = jobs.id
        WHERE jobs.id = NEW.job_id
          AND runs.id = NEW.run_id
          AND jobs.job_type = 'agent.run.v1'
          AND jobs.state = 'running'
          AND runs.state = 'running'
          AND (
              (json_extract(jobs.payload_json, '$.schema_id') = 'agent.run.sequential.job_metadata.v1'
                  AND json_extract(NEW.delegation_scope_json, '$.command_origin') IN ('local.cli', 'local.http'))
              OR (json_extract(jobs.payload_json, '$.schema_id') = 'agent.run.remote_channel.job_metadata.v1'
                  AND json_extract(NEW.delegation_scope_json, '$.command_origin') = 'remote.channel'
                  AND json_extract(jobs.payload_json, '$.initiator.actor_id')
                      = json_extract(NEW.delegation_scope_json, '$.actor_id')
                  AND json_extract(jobs.payload_json, '$.initiator.remote_channel')
                      IS json_extract(NEW.delegation_scope_json, '$.remote_channel'))
          )
          AND json_extract(jobs.payload_json, '$.invocation_id') = NEW.invocation_id
          AND json_extract(jobs.payload_json, '$.delegation_id') = NEW.delegation_id
          AND json_extract(jobs.payload_json, '$.delegation_scope_digest')
              = NEW.delegation_scope_digest
          AND json_extract(jobs.payload_json, '$.plan_commitment')
              = json_extract(NEW.delegation_scope_json, '$.plan_commitment')
    ) THEN RAISE(ABORT, 'sequential delegation lifecycle is incoherent') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM moves WHERE moves.run_id = NEW.run_id
    ) THEN RAISE(ABORT, 'sequential delegation initialization must have zero moves') END;
END;

CREATE TRIGGER agent_run_sequential_delegations_revision_discipline
BEFORE UPDATE ON agent_run_sequential_delegations
BEGIN
    SELECT CASE WHEN OLD.state IN ('closed', 'quarantined')
        THEN RAISE(ABORT, 'terminal sequential delegation cannot change') END;
    SELECT CASE WHEN NEW.revision != OLD.revision + 1
        THEN RAISE(ABORT, 'sequential delegation revision must increment once') END;
    SELECT CASE WHEN NEW.state_changed_at < OLD.state_changed_at
        THEN RAISE(ABORT, 'sequential delegation time cannot move backwards') END;
    SELECT CASE WHEN NEW.allowance_reserved < OLD.allowance_reserved
        THEN RAISE(ABORT, 'sequential delegation allowance cannot be refunded') END;
END;

CREATE TRIGGER agent_run_sequential_delegations_scope_immutable
BEFORE UPDATE OF
    schema_id, schema_version, delegation_id, challenge_id, invocation_id,
    job_id, run_id, delegation_scope_json, delegation_scope_digest
ON agent_run_sequential_delegations
BEGIN
    SELECT RAISE(ABORT, 'sequential delegation scope is immutable');
END;

CREATE TRIGGER agent_run_sequential_move_prefix_initialize
AFTER INSERT ON agent_run_sequential_delegations
BEGIN
    INSERT INTO agent_run_sequential_move_prefixes (
        delegation_id, run_id, move_count, last_move_id, last_move_state
    ) VALUES (NEW.delegation_id, NEW.run_id, 0, NULL, NULL);
END;

CREATE TABLE agent_run_sequential_move_prefixes (
    delegation_id TEXT NOT NULL UNIQUE
        REFERENCES agent_run_sequential_delegations(delegation_id),
    run_id TEXT NOT NULL PRIMARY KEY REFERENCES runs(id),
    move_count INTEGER NOT NULL DEFAULT 0 CHECK (move_count >= 0),
    last_move_id TEXT UNIQUE REFERENCES moves(id),
    last_move_state TEXT CHECK (
        last_move_state IS NULL
        OR last_move_state IN ('pending', 'running', 'completed', 'failed', 'skipped')
    ),
    CHECK (
        (move_count = 0 AND last_move_id IS NULL AND last_move_state IS NULL)
        OR (move_count > 0 AND last_move_id IS NOT NULL AND last_move_state IS NOT NULL)
    )
);

CREATE TABLE "agent_tool_operation_approvals" (
    approval_id TEXT NOT NULL PRIMARY KEY REFERENCES branes(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    source_model_move_id TEXT NOT NULL REFERENCES moves(id),
    state TEXT NOT NULL CHECK (state IN ('prepared', 'approved', 'consumed', 'denied', 'expired', 'invalidated')),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision BETWEEN 1 AND 3),
    record_digest TEXT NOT NULL CHECK (
        length(record_digest) = 71 AND substr(record_digest, 1, 7) = 'sha256:'
        AND substr(record_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    record_json TEXT NOT NULL CHECK (
        length(CAST(record_json AS BLOB)) <= 16384
        AND json_valid(record_json) AND json_type(record_json) = 'object'
        AND json_extract(record_json, '$.schema_id') IN (
            'agent.run.tool_operation_approval.v1',
            'agent.run.tool_delegated_operation_approval.v1',
            'agent.run.tool_remembered_operation_approval.v1',
            'agent.run.remote_tool_operation_approval.v1',
            'agent.run.typed_tool_remembered_operation_approval.v1'
        )
        AND json_type(record_json, '$.schema_version') IS 'integer'
        AND json_extract(record_json, '$.schema_version') IS 1
        AND json_extract(record_json, '$.approval_id') IS approval_id
        AND json_extract(record_json, '$.run_id') IS run_id
        AND json_extract(record_json, '$.source_model_move_id') IS source_model_move_id
        AND json_extract(record_json, '$.state') IS state
        AND json_type(record_json, '$.revision') IS 'integer'
        AND json_extract(record_json, '$.revision') IS revision
    ),
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id)
);

CREATE UNIQUE INDEX agent_tool_one_pending_approval_per_run
    ON agent_tool_operation_approvals(run_id) WHERE state IN ('prepared', 'approved');

CREATE TABLE agent_tool_remote_sources (
    source_brane_id TEXT PRIMARY KEY NOT NULL REFERENCES branes(id),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision > 0),
    state TEXT NOT NULL CHECK (state IN ('active', 'disabled', 'deleted')),
    content_json TEXT NOT NULL CHECK (
        length(CAST(content_json AS BLOB)) <= 8192 AND json_valid(content_json)
        AND json_type(content_json) = 'object'
        AND json_extract(content_json, '$.schema_id') IS 'agent.tool.remote_source.custom.v1'
        AND json_type(content_json, '$.schema_version') IS 'integer'
        AND json_extract(content_json, '$.schema_version') IS 1
    ),
    content_digest TEXT NOT NULL,
    connection_id TEXT NOT NULL REFERENCES connections(connection_id),
    connection_created_event_id TEXT NOT NULL REFERENCES events(id),
    source_binding_digest TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id)
);

CREATE TABLE "command_idempotency" (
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

CREATE INDEX command_idempotency_expires_at_idx
ON command_idempotency (expires_at);

CREATE INDEX command_idempotency_state_updated_at_idx
ON command_idempotency (state, updated_at);

CREATE TABLE jobs (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0 AND id = trim(id)),
    job_type TEXT NOT NULL CHECK (length(trim(job_type)) > 0 AND job_type = trim(job_type)),
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    payload_json TEXT NOT NULL CHECK (
        json_valid(payload_json)
        AND json_type(payload_json) = 'object'
    ),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0 AND updated_at = trim(updated_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX jobs_active_work_order_idx
    ON jobs(created_at, id) WHERE state IN ('queued', 'running');

CREATE INDEX jobs_state_idx ON jobs(state);

CREATE TRIGGER jobs_memory_revectorization_authorization_identity_guard
BEFORE UPDATE OF id, job_type, payload_json ON jobs
WHEN EXISTS (
    SELECT 1
    FROM memory_revectorization_job_authorizations
    WHERE job_id = OLD.id
) AND (
    NEW.id IS NOT OLD.id
    OR NEW.job_type IS NOT OLD.job_type
    OR NEW.payload_json IS NOT OLD.payload_json
)
BEGIN
    SELECT RAISE(ABORT, 'authorized Memory revectorization Job identity is immutable');
END;

CREATE TRIGGER jobs_memory_revectorization_authorization_terminal_guard
BEFORE UPDATE OF state ON jobs
WHEN (OLD.job_type = 'memory.revectorize.v1' OR NEW.job_type = 'memory.revectorize.v1')
    AND NEW.state IN ('completed', 'failed', 'cancelled')
    AND NOT EXISTS (
        SELECT 1
        FROM memory_revectorization_job_authorizations
        WHERE job_id = OLD.id
            AND state = 'invalidated'
    )
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization authorization must be invalidated first');
END;

CREATE TRIGGER jobs_memory_revectorization_terminal_insert_guard
BEFORE INSERT ON jobs
WHEN NEW.job_type = 'memory.revectorize.v1'
    AND NEW.state IN ('completed', 'failed', 'cancelled')
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization Job cannot begin terminal');
END;

CREATE TRIGGER jobs_relevance_host_projection_identity_guard
BEFORE UPDATE OF id, job_type, payload_json ON jobs
WHEN EXISTS (
    SELECT 1 FROM relevance_host_projection_coordination WHERE job_id = OLD.id
)
BEGIN
    SELECT RAISE(ABORT, 'authorized host relevance projection Job identity is immutable');
END;

CREATE TRIGGER jobs_relevance_host_projection_terminal_guard
BEFORE UPDATE OF state ON jobs
WHEN (OLD.job_type = 'relevance.projection.host_local.v1'
        OR NEW.job_type = 'relevance.projection.host_local.v1')
    AND NEW.state IN ('completed', 'failed', 'cancelled')
    AND NOT (
        (NEW.state = 'completed' AND EXISTS (
            SELECT 1 FROM relevance_host_projection_coordination
            WHERE job_id = OLD.id AND promoted_at IS NOT NULL
        ))
        OR (NEW.state IN ('failed', 'cancelled') AND EXISTS (
            SELECT 1 FROM relevance_host_projection_coordination
            WHERE job_id = OLD.id AND lifecycle_state = 'invalidated'
        ))
        OR (NEW.state = 'failed' AND EXISTS (
            SELECT 1 FROM relevance_host_projection_abandonments
            WHERE job_id = OLD.id
        ))
    )
BEGIN
    SELECT RAISE(ABORT, 'host relevance projection coordination must terminalize first');
END;

CREATE TRIGGER jobs_relevance_host_projection_terminal_insert_guard
BEFORE INSERT ON jobs
WHEN NEW.job_type = 'relevance.projection.host_local.v1'
    AND NEW.state IN ('completed', 'failed', 'cancelled')
BEGIN
    SELECT RAISE(ABORT, 'host relevance projection Job cannot begin terminal');
END;

CREATE TABLE moves (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0 AND id = trim(id)),
    run_id TEXT NOT NULL CHECK (length(trim(run_id)) > 0 AND run_id = trim(run_id))
        REFERENCES runs(id),
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    move_type TEXT NOT NULL CHECK (
        length(trim(move_type)) > 0
        AND move_type = trim(move_type)
    ),
    state TEXT NOT NULL CHECK (state IN ('pending', 'running', 'completed', 'failed', 'skipped')),
    payload_json TEXT NOT NULL CHECK (
        json_valid(payload_json)
        AND json_type(payload_json) = 'object'
    ),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0 AND updated_at = trim(updated_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (run_id, sequence)
);

CREATE INDEX moves_run_id_sequence_idx ON moves(run_id, sequence);

CREATE INDEX moves_state_idx ON moves(state);

CREATE TRIGGER agent_run_sequential_move_delete_forbidden
BEFORE DELETE ON moves
WHEN EXISTS (
    SELECT 1 FROM agent_run_sequential_move_prefixes WHERE run_id = OLD.run_id
)
BEGIN
    SELECT RAISE(ABORT, 'sequential Moves are durable');
END;

CREATE TRIGGER agent_run_sequential_move_identity_immutable
BEFORE UPDATE OF id, run_id, sequence, move_type, payload_json ON moves
WHEN EXISTS (
    SELECT 1 FROM agent_run_sequential_move_prefixes WHERE run_id = OLD.run_id
)
BEGIN
    SELECT RAISE(ABORT, 'sequential Move identity and metadata are immutable');
END;

CREATE TRIGGER agent_run_sequential_move_prefix_after_insert
AFTER INSERT ON moves
WHEN EXISTS (
    SELECT 1 FROM agent_run_sequential_move_prefixes WHERE run_id = NEW.run_id
)
BEGIN
    UPDATE agent_run_sequential_move_prefixes
    SET move_count = move_count + 1,
        last_move_id = NEW.id,
        last_move_state = NEW.state
    WHERE run_id = NEW.run_id;
END;

CREATE TRIGGER agent_run_sequential_move_prefix_after_state_update
AFTER UPDATE OF state ON moves
WHEN EXISTS (
    SELECT 1 FROM agent_run_sequential_move_prefixes WHERE run_id = OLD.run_id
)
BEGIN
    UPDATE agent_run_sequential_move_prefixes
    SET last_move_state = NEW.state
    WHERE run_id = OLD.run_id AND last_move_id = OLD.id;
END;

CREATE TRIGGER agent_run_sequential_move_prefix_before_insert
BEFORE INSERT ON moves
WHEN EXISTS (
    SELECT 1 FROM agent_run_sequential_move_prefixes WHERE run_id = NEW.run_id
)
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM agent_run_sequential_move_prefixes
        WHERE run_id = NEW.run_id
          AND NEW.sequence = move_count + 1
          AND NEW.state = 'pending'
          AND (
              (move_count = 0 AND last_move_id IS NULL AND last_move_state IS NULL)
              OR (move_count > 0 AND last_move_id IS NOT NULL AND last_move_state = 'completed')
          )
    ) THEN RAISE(ABORT, 'sequential Move does not extend the completed prefix') END;
END;

CREATE TRIGGER agent_run_sequential_move_prefix_before_state_update
BEFORE UPDATE OF state ON moves
WHEN EXISTS (
    SELECT 1 FROM agent_run_sequential_move_prefixes WHERE run_id = OLD.run_id
)
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM agent_run_sequential_move_prefixes
        WHERE run_id = OLD.run_id
          AND last_move_id = OLD.id
          AND last_move_state = OLD.state
          AND (
              (OLD.state = 'pending' AND NEW.state = 'running')
              OR (OLD.state = 'running' AND NEW.state IN ('completed', 'failed'))
          )
    ) THEN RAISE(ABORT, 'sequential Move state transition is not the live tail') END;
END;

CREATE TABLE runs (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0 AND id = trim(id)),
    job_id TEXT NOT NULL CHECK (length(trim(job_id)) > 0 AND job_id = trim(job_id))
        REFERENCES jobs(id),
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0 AND updated_at = trim(updated_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX runs_job_id_idx ON runs(job_id);

CREATE INDEX runs_state_idx ON runs(state);

