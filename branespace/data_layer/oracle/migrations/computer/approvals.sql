-- Run computer approval metadata and the exact pending-run exclusion.
CREATE TABLE agent_run_sequential_computer_operation_approvals (
    schema_id VARCHAR2(256 BYTE) NOT NULL CHECK (schema_id IN ('agent.run.computer_operation_approval.v1', 'agent.run.remote_channel.computer_approval.v1')),
    schema_version NUMBER(19) NOT NULL CHECK (schema_version = 1),
    approval_id VARCHAR2(256 BYTE) PRIMARY KEY,
    invocation_id VARCHAR2(36 BYTE) NOT NULL,
    job_id VARCHAR2(36 BYTE) NOT NULL REFERENCES jobs(id),
    run_id VARCHAR2(36 BYTE) NOT NULL REFERENCES runs(id),
    delegation_id VARCHAR2(36 BYTE) NOT NULL REFERENCES agent_run_sequential_delegations(delegation_id),
    worker_generation_id VARCHAR2(36 BYTE) NOT NULL,
    callback_ordinal NUMBER(19) NOT NULL CHECK (callback_ordinal > 0),
    predicate_ordinal NUMBER(19) NOT NULL CHECK (predicate_ordinal BETWEEN 1 AND 16),
    expected_delegation_revision NUMBER(19) NOT NULL CHECK (expected_delegation_revision > 0),
    operation_id VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    prospective_allowance_ordinal NUMBER(19) NOT NULL CHECK (prospective_allowance_ordinal BETWEEN 1 AND 9007199254740991),
    operation_request_commitment VARCHAR2(76 BYTE) NOT NULL UNIQUE,
    approval_plan_commitment VARCHAR2(76 BYTE) NOT NULL UNIQUE,
    fingerprint VARCHAR2(16 BYTE) NOT NULL,
    presenter_session_id VARCHAR2(36 BYTE),
    presenter_nonce VARCHAR2(43 BYTE) NOT NULL UNIQUE,
    presenter_id VARCHAR2(256 BYTE) NOT NULL,
    approval_method VARCHAR2(256 BYTE) NOT NULL,
    state VARCHAR2(256 BYTE) NOT NULL CHECK (state IN ('prepared', 'approved', 'consumed', 'expired', 'invalidated')),
    issued_at VARCHAR2(24 BYTE) NOT NULL,
    expires_at VARCHAR2(24 BYTE) NOT NULL,
    state_changed_at VARCHAR2(24 BYTE) NOT NULL,
    approved_at VARCHAR2(24 BYTE),
    consumed_at VARCHAR2(24 BYTE),
    invalidation_code VARCHAR2(256 BYTE),
    remote_channel_json CLOB CHECK (remote_channel_json IS NULL OR remote_channel_json IS JSON STRICT),
    presenter_decision_proof_digest VARCHAR2(71 BYTE),
    UNIQUE (run_id, callback_ordinal)
)
/
CREATE UNIQUE INDEX sequential_computer_approval_pending ON agent_run_sequential_computer_operation_approvals (
    CASE WHEN state IN ('prepared','approved') THEN run_id END
)
/
CREATE INDEX sequential_computer_approval_history ON agent_run_sequential_computer_operation_approvals(run_id,issued_at,approval_id)
/
CREATE TRIGGER sequential_computer_approval_shape
BEFORE INSERT OR UPDATE ON agent_run_sequential_computer_operation_approvals
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    IF :NEW.remote_channel_json IS NOT NULL THEN
        SELECT COUNT(*) INTO valid FROM dual WHERE JSON_EXISTS(:NEW.remote_channel_json,'$?(@.type() == "object")');
        IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20022,'Computer approval channel projection is invalid'); END IF;
    END IF;
END;
/
