CREATE TABLE agent_run_sequential_computer_operation_approvals (
    schema_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (schema_id IN ('agent.run.computer_operation_approval.v1', 'agent.run.remote_channel.computer_approval.v1')),
    schema_version BIGINT NOT NULL CHECK (schema_version = 1),
    approval_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    invocation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    run_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    delegation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    worker_generation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    callback_ordinal BIGINT NOT NULL CHECK (callback_ordinal > 0),
    predicate_ordinal BIGINT NOT NULL CHECK (predicate_ordinal BETWEEN 1 AND 16),
    expected_delegation_revision BIGINT NOT NULL CHECK (expected_delegation_revision > 0),
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    prospective_allowance_ordinal BIGINT NOT NULL CHECK (prospective_allowance_ordinal BETWEEN 1 AND 9007199254740991),
    operation_request_commitment nvarchar(76) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    approval_plan_commitment nvarchar(76) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    fingerprint nvarchar(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    presenter_session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    presenter_nonce nvarchar(43) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    presenter_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    approval_method nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('prepared', 'approved', 'consumed', 'expired', 'invalidated')),
    issued_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    expires_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state_changed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    approved_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    consumed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    invalidation_code nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8,
    remote_channel_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (remote_channel_json IS NULL OR ISJSON(remote_channel_json,VALUE)=1),
    presenter_decision_proof_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    FOREIGN KEY (job_id) REFERENCES jobs(id),
    FOREIGN KEY (run_id) REFERENCES runs(id),
    FOREIGN KEY (delegation_id) REFERENCES agent_run_sequential_delegations(delegation_id)
)
/
CREATE UNIQUE INDEX agent_run_sequential_computer_operation_approvals_u1 ON agent_run_sequential_computer_operation_approvals(operation_id)
/
CREATE UNIQUE INDEX agent_run_sequential_computer_operation_approvals_u2 ON agent_run_sequential_computer_operation_approvals(operation_request_commitment)
/
CREATE UNIQUE INDEX agent_run_sequential_computer_operation_approvals_u3 ON agent_run_sequential_computer_operation_approvals(approval_plan_commitment)
/
CREATE UNIQUE INDEX agent_run_sequential_computer_operation_approvals_u4 ON agent_run_sequential_computer_operation_approvals(presenter_nonce)
/
CREATE UNIQUE INDEX agent_run_sequential_computer_operation_approvals_u5 ON agent_run_sequential_computer_operation_approvals(run_id,callback_ordinal)
/
CREATE UNIQUE INDEX sequential_computer_approval_pending ON agent_run_sequential_computer_operation_approvals(run_id) WHERE state IN ('prepared','approved')
/
CREATE INDEX sequential_computer_approval_history ON agent_run_sequential_computer_operation_approvals (run_id,
    issued_at,
    approval_id)
/
