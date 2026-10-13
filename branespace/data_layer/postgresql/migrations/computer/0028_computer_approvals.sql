-- Existing computer-approval metadata for terminal inspection. Native dispatch
-- and approval mutation remain unadmitted until their complete owners are ported.
CREATE TABLE agent_run_sequential_computer_operation_approvals (
    schema_id TEXT COLLATE "C" NOT NULL CHECK (schema_id IN ('agent.run.computer_operation_approval.v1', 'agent.run.remote_channel.computer_approval.v1')),
    schema_version BIGINT NOT NULL CHECK (schema_version = 1),
    approval_id TEXT COLLATE "C" PRIMARY KEY,
    invocation_id TEXT COLLATE "C" NOT NULL,
    job_id TEXT COLLATE "C" NOT NULL REFERENCES jobs(id),
    run_id TEXT COLLATE "C" NOT NULL REFERENCES runs(id),
    delegation_id TEXT COLLATE "C" NOT NULL REFERENCES agent_run_sequential_delegations(delegation_id),
    worker_generation_id TEXT COLLATE "C" NOT NULL,
    callback_ordinal BIGINT NOT NULL CHECK (callback_ordinal > 0),
    predicate_ordinal BIGINT NOT NULL CHECK (predicate_ordinal BETWEEN 1 AND 16),
    expected_delegation_revision BIGINT NOT NULL CHECK (expected_delegation_revision > 0),
    operation_id TEXT COLLATE "C" NOT NULL UNIQUE,
    prospective_allowance_ordinal BIGINT NOT NULL CHECK (prospective_allowance_ordinal BETWEEN 1 AND 9007199254740991),
    operation_request_commitment TEXT COLLATE "C" NOT NULL UNIQUE,
    approval_plan_commitment TEXT COLLATE "C" NOT NULL UNIQUE,
    fingerprint TEXT COLLATE "C" NOT NULL,
    presenter_session_id TEXT COLLATE "C",
    presenter_nonce TEXT COLLATE "C" NOT NULL UNIQUE,
    presenter_id TEXT COLLATE "C" NOT NULL,
    approval_method TEXT COLLATE "C" NOT NULL,
    state TEXT COLLATE "C" NOT NULL CHECK (state IN ('prepared', 'approved', 'consumed', 'expired', 'invalidated')),
    issued_at TEXT COLLATE "C" NOT NULL,
    expires_at TEXT COLLATE "C" NOT NULL,
    state_changed_at TEXT COLLATE "C" NOT NULL,
    approved_at TEXT COLLATE "C",
    consumed_at TEXT COLLATE "C",
    invalidation_code TEXT COLLATE "C",
    remote_channel_json TEXT CHECK (remote_channel_json IS NULL OR jsonb_typeof(remote_channel_json::jsonb) = 'object'),
    presenter_decision_proof_digest TEXT COLLATE "C",
    UNIQUE (run_id, callback_ordinal)
);
CREATE UNIQUE INDEX sequential_computer_approval_pending_run
    ON agent_run_sequential_computer_operation_approvals(run_id)
    WHERE state IN ('prepared', 'approved');
CREATE INDEX sequential_computer_approval_run_history
    ON agent_run_sequential_computer_operation_approvals(run_id, issued_at, approval_id);
