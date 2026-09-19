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
            '$.consumed_at', '$.expires_at'
        ) = '{}'
        AND json_extract(delegation_scope_json, '$.schema_id')
            = 'computer.execute.run_delegation_scope.v1'
        AND json_extract(delegation_scope_json, '$.schema_version') = 1
        AND json_extract(delegation_scope_json, '$.delegation_id') = delegation_id
        AND json_extract(delegation_scope_json, '$.challenge_id') = challenge_id
        AND json_extract(delegation_scope_json, '$.invocation_id') = invocation_id
        AND json_extract(delegation_scope_json, '$.job_id') = job_id
        AND json_extract(delegation_scope_json, '$.run_id') = run_id
        AND json_extract(delegation_scope_json, '$.actor_id') = 'local.node.operator'
        AND json_extract(delegation_scope_json, '$.command_origin') IN ('local.cli', 'local.http')
        AND json_type(delegation_scope_json, '$.authority_scope') = 'text'
        AND length(json_extract(delegation_scope_json, '$.authority_scope')) BETWEEN 1 AND 8192
        AND json_extract(delegation_scope_json, '$.execution_profile')
            = 'agent.run.sequential.trusted_host.v1'
        AND json_extract(delegation_scope_json, '$.computer_output_flow_id')
            = 'computer.output_to_agent_bound_model_and_local_operator.v1'
        AND json_type(delegation_scope_json, '$.predicate_count') = 'integer'
        AND json_extract(delegation_scope_json, '$.predicate_count') BETWEEN 1 AND 16
        AND json_type(delegation_scope_json, '$.allowance_total') = 'integer'
        AND json_extract(delegation_scope_json, '$.allowance_total') BETWEEN 1 AND 16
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
            BETWEEN 1 AND 3600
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

-- Bounded restart inspection locates metadata facts by their content-free
-- lifecycle identities without scanning every historical event of a type.
CREATE INDEX events_type_invocation_sequence_idx
ON events (
    event_type,
    CASE WHEN json_valid(payload_json)
        THEN json_extract(payload_json, '$.invocation_id') END,
    sequence
);

CREATE INDEX events_type_move_sequence_idx
ON events (
    event_type,
    CASE WHEN json_valid(payload_json)
        THEN json_extract(payload_json, '$.move_id') END,
    sequence
);

CREATE INDEX events_type_parent_operation_sequence_idx
ON events (
    event_type,
    CASE WHEN json_valid(payload_json)
        THEN json_extract(payload_json, '$.parent_operation_id') END,
    sequence
);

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
          AND json_extract(jobs.payload_json, '$.schema_id')
              = 'agent.run.sequential.job_metadata.v1'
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

CREATE TRIGGER agent_run_sequential_move_prefix_initialize
AFTER INSERT ON agent_run_sequential_delegations
BEGIN
    INSERT INTO agent_run_sequential_move_prefixes (
        delegation_id, run_id, move_count, last_move_id, last_move_state
    ) VALUES (NEW.delegation_id, NEW.run_id, 0, NULL, NULL);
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

CREATE TRIGGER agent_run_sequential_move_identity_immutable
BEFORE UPDATE OF id, run_id, sequence, move_type, payload_json ON moves
WHEN EXISTS (
    SELECT 1 FROM agent_run_sequential_move_prefixes WHERE run_id = OLD.run_id
)
BEGIN
    SELECT RAISE(ABORT, 'sequential Move identity and metadata are immutable');
END;

CREATE TRIGGER agent_run_sequential_move_delete_forbidden
BEFORE DELETE ON moves
WHEN EXISTS (
    SELECT 1 FROM agent_run_sequential_move_prefixes WHERE run_id = OLD.run_id
)
BEGIN
    SELECT RAISE(ABORT, 'sequential Moves are durable');
END;

CREATE TRIGGER agent_run_sequential_delegations_scope_immutable
BEFORE UPDATE OF
    schema_id, schema_version, delegation_id, challenge_id, invocation_id,
    job_id, run_id, delegation_scope_json, delegation_scope_digest
ON agent_run_sequential_delegations
BEGIN
    SELECT RAISE(ABORT, 'sequential delegation scope is immutable');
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

CREATE TRIGGER agent_run_sequential_delegations_delete_forbidden
BEFORE DELETE ON agent_run_sequential_delegations
BEGIN
    SELECT RAISE(ABORT, 'sequential delegation records are durable');
END;
