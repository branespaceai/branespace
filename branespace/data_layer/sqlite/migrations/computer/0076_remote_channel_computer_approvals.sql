-- ADR-170: remote one-use computer approval; preserve existing operations and receipts.

CREATE TABLE migration_0076_approvals AS SELECT *, NULL AS remote_channel_json, NULL AS presenter_decision_proof_digest FROM agent_run_sequential_computer_operation_approvals;

DROP TRIGGER agent_run_sequential_computer_approvals_transition_discipline;

DROP TRIGGER agent_run_sequential_computer_approvals_approve_coherence;

DROP TRIGGER agent_run_sequential_computer_approvals_consume_coherence;

DROP TRIGGER agent_run_sequential_computer_approvals_cancel_coherence;

DROP TRIGGER agent_run_sequential_computer_approvals_insert_coherence;

DROP TABLE agent_run_sequential_computer_operation_approvals;

CREATE TABLE agent_run_sequential_computer_operation_approvals (
    schema_id TEXT NOT NULL CHECK (
        schema_id IN ('agent.run.computer_operation_approval.v1', 'agent.run.remote_channel.computer_approval.v1')
    ),
    schema_version INTEGER NOT NULL CHECK (schema_version = 1),
    approval_id TEXT NOT NULL PRIMARY KEY CHECK (
        length(approval_id) = 36
        AND approval_id = lower(approval_id)
        AND substr(approval_id, 9, 1) = '-'
        AND substr(approval_id, 14, 1) = '-'
        AND substr(approval_id, 19, 1) = '-'
        AND substr(approval_id, 24, 1) = '-'
        AND approval_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    invocation_id TEXT NOT NULL CHECK (
        length(invocation_id) = 36
        AND invocation_id = lower(invocation_id)
        AND substr(invocation_id, 9, 1) = '-'
        AND substr(invocation_id, 14, 1) = '-'
        AND substr(invocation_id, 19, 1) = '-'
        AND substr(invocation_id, 24, 1) = '-'
        AND invocation_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    job_id TEXT NOT NULL REFERENCES jobs(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    delegation_id TEXT NOT NULL
        REFERENCES agent_run_sequential_delegations(delegation_id),
    worker_generation_id TEXT NOT NULL CHECK (
        length(worker_generation_id) = 36
        AND worker_generation_id = lower(worker_generation_id)
        AND substr(worker_generation_id, 9, 1) = '-'
        AND substr(worker_generation_id, 14, 1) = '-'
        AND substr(worker_generation_id, 19, 1) = '-'
        AND substr(worker_generation_id, 24, 1) = '-'
        AND worker_generation_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    callback_ordinal INTEGER NOT NULL CHECK (
        typeof(callback_ordinal) = 'integer' AND callback_ordinal > 0
    ),
    predicate_ordinal INTEGER NOT NULL CHECK (
        typeof(predicate_ordinal) = 'integer'
        AND predicate_ordinal BETWEEN 1 AND 16
    ),
    expected_delegation_revision INTEGER NOT NULL CHECK (
        typeof(expected_delegation_revision) = 'integer'
        AND expected_delegation_revision > 0
    ),
    operation_id TEXT NOT NULL UNIQUE CHECK (
        length(operation_id) = 36
        AND operation_id = lower(operation_id)
        AND substr(operation_id, 9, 1) = '-'
        AND substr(operation_id, 14, 1) = '-'
        AND substr(operation_id, 19, 1) = '-'
        AND substr(operation_id, 24, 1) = '-'
        AND operation_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    prospective_allowance_ordinal INTEGER NOT NULL CHECK (
        typeof(prospective_allowance_ordinal) = 'integer'
        AND prospective_allowance_ordinal BETWEEN 1 AND 9007199254740991
    ),
    operation_request_commitment TEXT NOT NULL UNIQUE CHECK (
        length(operation_request_commitment) = 76
        AND substr(operation_request_commitment, 1, 12) = 'hmac-sha256:'
        AND substr(operation_request_commitment, 13)
            NOT GLOB '*[^0123456789abcdef]*'
    ),
    approval_plan_commitment TEXT NOT NULL UNIQUE CHECK (
        length(approval_plan_commitment) = 76
        AND substr(approval_plan_commitment, 1, 12) = 'hmac-sha256:'
        AND substr(approval_plan_commitment, 13)
            NOT GLOB '*[^0123456789abcdef]*'
    ),
    fingerprint TEXT NOT NULL CHECK (
        length(fingerprint) = 16
        AND fingerprint NOT GLOB '*[^0123456789abcdef]*'
        AND fingerprint = substr(approval_plan_commitment, 13, 16)
    ),
    presenter_session_id TEXT CHECK (
        presenter_session_id IS NULL
        OR (
            length(presenter_session_id) = 36
            AND presenter_session_id = lower(presenter_session_id)
            AND substr(presenter_session_id, 9, 1) = '-'
            AND substr(presenter_session_id, 14, 1) = '-'
            AND substr(presenter_session_id, 19, 1) = '-'
            AND substr(presenter_session_id, 24, 1) = '-'
            AND presenter_session_id NOT GLOB '*[^0123456789abcdef-]*'
        )
    ),
    presenter_nonce TEXT NOT NULL UNIQUE CHECK (
        length(presenter_nonce) = 43
        AND presenter_nonce NOT GLOB '*[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-]*'
    ),
    presenter_id TEXT NOT NULL CHECK (
        presenter_id IN (
            'agent.run.presenter.local_cli_controlling_tty.v1',
            'agent.run.presenter.local_web_shell.v1',
            'agent.run.presenter.remote_channel.v1'
        )
    ),
    approval_method TEXT NOT NULL CHECK (
        approval_method IN (
            'agent.run.approval.controlling_tty_exact_phrase.v1',
            'agent.run.approval.local_web_shell_explicit_action.v1',
            'exact_remote_channel_control'
        )
    ),
    state TEXT NOT NULL CHECK (
        state IN ('prepared', 'approved', 'consumed', 'expired', 'invalidated')
    ),
    issued_at TEXT NOT NULL CHECK (
        length(issued_at) = 20
        AND unixepoch(issued_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', issued_at) = issued_at
    ),
    expires_at TEXT NOT NULL CHECK (
        length(expires_at) = 20
        AND unixepoch(expires_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', expires_at) = expires_at
        AND unixepoch(expires_at) > unixepoch(issued_at)
        AND unixepoch(expires_at) - unixepoch(issued_at) <= 300
    ),
    state_changed_at TEXT NOT NULL CHECK (
        length(state_changed_at) = 20
        AND unixepoch(state_changed_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', state_changed_at) = state_changed_at
        AND state_changed_at >= issued_at
    ),
    approved_at TEXT CHECK (
        approved_at IS NULL
        OR (
            length(approved_at) = 20
            AND unixepoch(approved_at) IS NOT NULL
            AND strftime('%Y-%m-%dT%H:%M:%SZ', approved_at) = approved_at
            AND approved_at >= issued_at
            AND approved_at < expires_at
        )
    ),
    consumed_at TEXT CHECK (
        consumed_at IS NULL
        OR (
            length(consumed_at) = 20
            AND unixepoch(consumed_at) IS NOT NULL
            AND strftime('%Y-%m-%dT%H:%M:%SZ', consumed_at) = consumed_at
        )
    ),
    invalidation_code TEXT CHECK (
        invalidation_code IS NULL
        OR invalidation_code IN (
            'presenter_denied', 'run_cancelled', 'generation_changed',
            'binding_changed', 'delegation_changed', 'worker_unavailable'
        )
    ),
    remote_channel_json TEXT,
    presenter_decision_proof_digest TEXT,
    CHECK (
        (schema_id = 'agent.run.computer_operation_approval.v1'
            AND remote_channel_json IS NULL AND presenter_decision_proof_digest IS NULL
            AND presenter_id != 'agent.run.presenter.remote_channel.v1')
        OR (schema_id = 'agent.run.remote_channel.computer_approval.v1'
            AND remote_channel_json IS NOT NULL AND json_valid(remote_channel_json)
            AND json_type(remote_channel_json) IS 'object'
            AND json(remote_channel_json) IS remote_channel_json
            AND presenter_id = 'agent.run.presenter.remote_channel.v1'
            AND (presenter_decision_proof_digest IS NULL OR (
                length(presenter_decision_proof_digest) = 71
                AND substr(presenter_decision_proof_digest, 1, 7) = 'sha256:'
                AND substr(presenter_decision_proof_digest, 8) NOT GLOB '*[^0123456789abcdef]*'))
            AND (state NOT IN ('approved', 'consumed') AND invalidation_code IS NOT 'presenter_denied'
                OR presenter_decision_proof_digest IS NOT NULL))
    ),
    UNIQUE (run_id, callback_ordinal),
    CHECK (
        (
            presenter_session_id IS NULL
            AND presenter_id = 'agent.run.presenter.local_cli_controlling_tty.v1'
            AND approval_method
                = 'agent.run.approval.controlling_tty_exact_phrase.v1'
        ) OR (
            presenter_session_id IS NOT NULL
            AND presenter_id = 'agent.run.presenter.local_web_shell.v1'
            AND approval_method
                = 'agent.run.approval.local_web_shell_explicit_action.v1'
        ) OR (
            presenter_session_id IS NOT NULL
            AND presenter_id = 'agent.run.presenter.remote_channel.v1'
            AND approval_method = 'exact_remote_channel_control'
        )
    ),
    CHECK (
        (
            state = 'prepared'
            AND state_changed_at = issued_at
            AND approved_at IS NULL
            AND consumed_at IS NULL
            AND invalidation_code IS NULL
        ) OR (
            state = 'approved'
            AND state_changed_at = approved_at
            AND consumed_at IS NULL
            AND invalidation_code IS NULL
        ) OR (
            state = 'consumed'
            AND approved_at IS NOT NULL
            AND state_changed_at = consumed_at
            AND approved_at <= consumed_at
            AND consumed_at < expires_at
            AND invalidation_code IS NULL
        ) OR (
            state = 'expired'
            AND state_changed_at >= expires_at
            AND consumed_at IS NULL
            AND invalidation_code IS NULL
            AND (approved_at IS NULL OR approved_at <= state_changed_at)
        ) OR (
            state = 'invalidated'
            AND consumed_at IS NULL
            AND invalidation_code IS NOT NULL
            AND (approved_at IS NULL OR approved_at <= state_changed_at)
        )
    )
);

INSERT INTO agent_run_sequential_computer_operation_approvals SELECT * FROM migration_0076_approvals;

DROP TABLE migration_0076_approvals;

CREATE UNIQUE INDEX agent_run_sequential_computer_approvals_nonterminal_run_uq
ON agent_run_sequential_computer_operation_approvals (run_id)
WHERE state IN ('prepared', 'approved');

CREATE INDEX agent_run_sequential_computer_approvals_state_expiry_idx
ON agent_run_sequential_computer_operation_approvals (
    state, expires_at, approval_id
);

CREATE TRIGGER agent_run_sequential_computer_approvals_transition_discipline
BEFORE UPDATE ON agent_run_sequential_computer_operation_approvals
BEGIN
    SELECT CASE WHEN OLD.state IN ('consumed', 'expired', 'invalidated')
        OR NEW.schema_id != OLD.schema_id
        OR NEW.schema_version != OLD.schema_version
        OR NEW.remote_channel_json IS NOT OLD.remote_channel_json
        OR (OLD.presenter_decision_proof_digest IS NOT NULL
            AND NEW.presenter_decision_proof_digest IS NOT OLD.presenter_decision_proof_digest)
        OR NEW.approval_id != OLD.approval_id
        OR NEW.invocation_id != OLD.invocation_id
        OR NEW.job_id != OLD.job_id
        OR NEW.run_id != OLD.run_id
        OR NEW.delegation_id != OLD.delegation_id
        OR NEW.worker_generation_id != OLD.worker_generation_id
        OR NEW.callback_ordinal != OLD.callback_ordinal
        OR NEW.predicate_ordinal != OLD.predicate_ordinal
        OR NEW.expected_delegation_revision != OLD.expected_delegation_revision
        OR NEW.operation_id != OLD.operation_id
        OR NEW.prospective_allowance_ordinal != OLD.prospective_allowance_ordinal
        OR NEW.operation_request_commitment != OLD.operation_request_commitment
        OR NEW.approval_plan_commitment != OLD.approval_plan_commitment
        OR NEW.fingerprint != OLD.fingerprint
        OR NEW.presenter_session_id IS NOT OLD.presenter_session_id
        OR NEW.presenter_nonce != OLD.presenter_nonce
        OR NEW.presenter_id != OLD.presenter_id
        OR NEW.approval_method != OLD.approval_method
        OR NEW.issued_at != OLD.issued_at
        OR NEW.expires_at != OLD.expires_at
        OR NEW.state_changed_at < OLD.state_changed_at
        OR (
            NEW.state = 'invalidated'
            AND NEW.invalidation_code = 'presenter_denied'
            AND NEW.state_changed_at >= OLD.expires_at
        )
        OR NOT (
            (OLD.state = 'prepared' AND NEW.state IN (
                'approved', 'expired', 'invalidated'
            ))
            OR (OLD.state = 'approved' AND NEW.state IN (
                'consumed', 'expired', 'invalidated'
            ))
        )
        THEN RAISE(ABORT, 'computer operation approval transition is invalid') END;
END;

CREATE TRIGGER agent_run_sequential_computer_approvals_approve_coherence
BEFORE UPDATE OF state ON agent_run_sequential_computer_operation_approvals
WHEN OLD.state = 'prepared' AND NEW.state = 'approved'
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM agent_run_sequential_delegations AS delegation
        JOIN jobs ON jobs.id = delegation.job_id
        JOIN runs ON runs.id = delegation.run_id
        WHERE delegation.delegation_id = OLD.delegation_id
          AND delegation.revision = OLD.expected_delegation_revision
          AND delegation.state = 'active'
          AND delegation.active_operation_id IS NULL
          AND delegation.next_allowance_ordinal = OLD.prospective_allowance_ordinal
          AND NEW.state_changed_at
              < json_extract(delegation.delegation_scope_json, '$.expires_at')
          AND jobs.state = 'running'
          AND runs.state = 'running'
    ) THEN RAISE(ABORT, 'computer operation approval authority changed') END;
END;

CREATE TRIGGER agent_run_sequential_computer_approvals_consume_coherence
BEFORE UPDATE OF state ON agent_run_sequential_computer_operation_approvals
WHEN OLD.state = 'approved' AND NEW.state = 'consumed'
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM agent_run_sequential_delegations AS delegation
        JOIN jobs ON jobs.id = delegation.job_id
        JOIN runs ON runs.id = delegation.run_id
        WHERE delegation.delegation_id = OLD.delegation_id
          AND delegation.invocation_id = OLD.invocation_id
          AND delegation.job_id = OLD.job_id
          AND delegation.run_id = OLD.run_id
          AND delegation.revision = OLD.expected_delegation_revision
          AND delegation.state = 'active'
          AND delegation.active_operation_id IS NULL
          AND delegation.allowance_reserved
              < json_extract(delegation.delegation_scope_json, '$.allowance_total')
          AND delegation.next_allowance_ordinal = OLD.prospective_allowance_ordinal
          AND NEW.state_changed_at
              < json_extract(delegation.delegation_scope_json, '$.expires_at')
          AND jobs.job_type = 'agent.run.v1'
          AND jobs.state = 'running'
          AND runs.job_id = OLD.job_id
          AND runs.state = 'running'
    ) THEN RAISE(ABORT, 'computer T1 approval predicate failed') END;
END;

CREATE TRIGGER agent_run_sequential_computer_approvals_cancel_coherence
BEFORE UPDATE OF state ON agent_run_sequential_computer_operation_approvals
WHEN NEW.state = 'invalidated' AND NEW.invalidation_code = 'run_cancelled'
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM agent_run_sequential_delegations AS delegation
        WHERE delegation.delegation_id = OLD.delegation_id
          AND delegation.revision = OLD.expected_delegation_revision
          AND delegation.state IN ('active', 'exhausted', 'expired')
          AND delegation.active_operation_id IS NULL
    ) THEN RAISE(ABORT, 'computer approval cancellation predicate failed') END;
END;

CREATE TRIGGER agent_run_sequential_computer_approvals_insert_coherence
BEFORE INSERT ON agent_run_sequential_computer_operation_approvals
BEGIN
    SELECT CASE WHEN NEW.state != 'prepared'
        THEN RAISE(ABORT, 'new computer operation approval must be prepared') END;
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM agent_run_sequential_delegations AS delegation
        JOIN jobs ON jobs.id = delegation.job_id
        JOIN runs ON runs.id = delegation.run_id
        WHERE delegation.delegation_id = NEW.delegation_id
          AND delegation.invocation_id = NEW.invocation_id
          AND json_extract(delegation.delegation_scope_json, '$.remote_channel') IS json(NEW.remote_channel_json)
          AND delegation.job_id = NEW.job_id
          AND delegation.run_id = NEW.run_id
          AND delegation.state = 'active'
          AND delegation.revision = NEW.expected_delegation_revision
          AND delegation.active_operation_id IS NULL
          AND delegation.allowance_reserved
              < json_extract(delegation.delegation_scope_json, '$.allowance_total')
          AND delegation.next_allowance_ordinal = NEW.prospective_allowance_ordinal
          AND NEW.predicate_ordinal
              <= json_extract(delegation.delegation_scope_json, '$.predicate_count')
          AND NEW.issued_at >= delegation.state_changed_at
          AND NEW.issued_at
              < json_extract(delegation.delegation_scope_json, '$.expires_at')
          AND NEW.expires_at
              <= json_extract(delegation.delegation_scope_json, '$.expires_at')
          AND NOT EXISTS (
              SELECT 1
              FROM computer_execution_physical_resource_reservations AS reservation
              WHERE reservation.physical_resource_lock_id = json_extract(
                  delegation.delegation_scope_json,
                  '$.physical_resource_lock_id'
              )
          )
          AND jobs.job_type = 'agent.run.v1'
          AND jobs.state = 'running'
          AND runs.job_id = NEW.job_id
          AND runs.state = 'running'
    ) THEN RAISE(ABORT, 'computer operation approval T0 predicate failed') END;
END;
