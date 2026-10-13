-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE agent_run_sequential_computer_operation_approvals (
    schema_id VARCHAR(256) NOT NULL CHECK (schema_id IN ('agent.run.computer_operation_approval.v1', 'agent.run.remote_channel.computer_approval.v1')),
    schema_version BIGINT NOT NULL CHECK (schema_version = 1),
    approval_id VARCHAR(256) PRIMARY KEY,
    invocation_id VARCHAR(36) NOT NULL,
    job_id VARCHAR(36) NOT NULL,
    run_id VARCHAR(36) NOT NULL,
    delegation_id VARCHAR(36) NOT NULL,
    worker_generation_id VARCHAR(36) NOT NULL,
    callback_ordinal BIGINT NOT NULL CHECK (callback_ordinal > 0),
    predicate_ordinal BIGINT NOT NULL CHECK (predicate_ordinal BETWEEN 1 AND 16),
    expected_delegation_revision BIGINT NOT NULL CHECK (expected_delegation_revision > 0),
    operation_id VARCHAR(36) NOT NULL UNIQUE,
    prospective_allowance_ordinal BIGINT NOT NULL CHECK (prospective_allowance_ordinal BETWEEN 1 AND 9007199254740991),
    operation_request_commitment VARCHAR(76) NOT NULL UNIQUE,
    approval_plan_commitment VARCHAR(76) NOT NULL UNIQUE,
    fingerprint VARCHAR(16) NOT NULL,
    presenter_session_id VARCHAR(36),
    presenter_nonce VARCHAR(43) NOT NULL UNIQUE,
    presenter_id VARCHAR(256) NOT NULL,
    approval_method VARCHAR(256) NOT NULL,
    state VARCHAR(256) NOT NULL CHECK (state IN ('prepared', 'approved', 'consumed', 'expired', 'invalidated')),
    issued_at VARCHAR(24) NOT NULL,
    expires_at VARCHAR(24) NOT NULL,
    state_changed_at VARCHAR(24) NOT NULL,
    approved_at VARCHAR(24),
    consumed_at VARCHAR(24),
    invalidation_code VARCHAR(256),
    remote_channel_json LONGTEXT CHECK (remote_channel_json IS NULL OR JSON_VALID(remote_channel_json)=1),
    presenter_decision_proof_digest VARCHAR(71),
    UNIQUE (run_id, callback_ordinal),
    FOREIGN KEY (job_id) REFERENCES jobs(id),
    FOREIGN KEY (run_id) REFERENCES runs(id),
    FOREIGN KEY (delegation_id) REFERENCES agent_run_sequential_delegations(delegation_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX sequential_computer_approval_pending ON agent_run_sequential_computer_operation_approvals ((CASE WHEN state IN ('prepared','approved') THEN run_id END))
/
CREATE INDEX sequential_computer_approval_history ON agent_run_sequential_computer_operation_approvals (run_id,
    issued_at,
    approval_id)
/
CREATE TRIGGER sequential_computer_approval_shape_ins BEFORE INSERT ON agent_run_sequential_computer_operation_approvals FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    IF NEW.remote_channel_json IS NOT NULL THEN
        SELECT COUNT(*) INTO valid FROM dual WHERE ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object');
        IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20022,MESSAGE_TEXT='Computer approval channel projection is invalid'; END IF;
    END IF;
END
/
CREATE TRIGGER sequential_computer_approval_shape_upd BEFORE UPDATE ON agent_run_sequential_computer_operation_approvals FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    IF NEW.remote_channel_json IS NOT NULL THEN
        SELECT COUNT(*) INTO valid FROM dual WHERE ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object');
        IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20022,MESSAGE_TEXT='Computer approval channel projection is invalid'; END IF;
    END IF;
END
/
