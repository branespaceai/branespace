-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE agent_run_sequential_delegations (
    schema_id VARCHAR(256) NOT NULL CHECK (schema_id='computer.execute.run_delegation.v1'),
    schema_version TINYINT NOT NULL CHECK (schema_version=1),
    delegation_id VARCHAR(36) PRIMARY KEY,
    challenge_id VARCHAR(36) NOT NULL UNIQUE,
    invocation_id VARCHAR(36) NOT NULL UNIQUE,
    job_id VARCHAR(36) NOT NULL UNIQUE,
    run_id VARCHAR(36) NOT NULL UNIQUE,
    delegation_scope_json LONGTEXT NOT NULL CHECK (JSON_VALID(delegation_scope_json)=1),
    delegation_scope_digest VARCHAR(71) NOT NULL,
    state VARCHAR(11) NOT NULL CHECK (state IN ('active','exhausted','expired','revoked','closed','quarantined')),
    revision BIGINT NOT NULL CHECK (revision>0),
    allowance_reserved BIGINT NOT NULL CHECK (allowance_reserved>=0),
    next_allowance_ordinal BIGINT NOT NULL,
    active_operation_id VARCHAR(36),
    state_changed_at VARCHAR(24) NOT NULL,
    terminal_at VARCHAR(24),
    terminal_reason VARCHAR(32)
        CHECK (terminal_reason IN ('run_completed','run_failed','run_cancelled','computer_outcome_unknown')),
    CHECK (next_allowance_ordinal=allowance_reserved+1),
    FOREIGN KEY (job_id) REFERENCES jobs(id),
    FOREIGN KEY (run_id) REFERENCES runs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX sequential_delegations_state ON agent_run_sequential_delegations (state,
    state_changed_at,
    delegation_id)
/
CREATE TABLE agent_run_sequential_move_prefixes (
    delegation_id VARCHAR(36) NOT NULL UNIQUE,
    run_id VARCHAR(36) PRIMARY KEY,
    move_count BIGINT DEFAULT 0 NOT NULL CHECK (move_count>=0),
    last_move_id VARCHAR(36) UNIQUE,
    last_move_state VARCHAR(9) CHECK (last_move_state IN ('pending','running','completed','failed','skipped')),
    CHECK ((move_count=0 AND last_move_id IS NULL AND last_move_state IS NULL)
        OR (move_count>0 AND last_move_id IS NOT NULL AND last_move_state IS NOT NULL)),
    FOREIGN KEY (delegation_id) REFERENCES agent_run_sequential_delegations(delegation_id),
    FOREIGN KEY (run_id) REFERENCES runs(id),
    FOREIGN KEY (last_move_id) REFERENCES moves(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER sequential_delegation_shape_ins BEFORE INSERT ON agent_run_sequential_delegations FOR EACH ROW
BEGIN
DECLARE valid BIGINT;
DECLARE allowance BIGINT;

    SELECT COUNT(*) INTO valid FROM dual WHERE
        REGEXP_LIKE(NEW.delegation_scope_digest, '^sha256:[0-9a-f]{64}$', 'c')
        AND ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.delegation_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.delegation_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.delegation_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.delegation_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.challenge_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.challenge_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.challenge_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.challenge_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.invocation_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.job_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.job_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.job_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.job_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.run_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.run_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.run_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.run_id AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin IN ('computer.execute.run_delegation_scope.v1','computer.execute.remote_channel.run_scope.v1') AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.schema_version')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.schema_version')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.schema_version')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.delegation_scope_json, '$.schema_version')=1 AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.concurrency')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.concurrency')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.concurrency')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.delegation_scope_json, '$.concurrency')=1 AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.allowance_total')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.allowance_total')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.allowance_total')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.delegation_scope_json, '$.allowance_total') >= 1 AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.allowance_total')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.delegation_scope_json, '$.allowance_total') <= 9007199254740991 AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.predicate_count')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.predicate_count')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.predicate_count')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.delegation_scope_json, '$.predicate_count') >= 1 AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.predicate_count')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.delegation_scope_json, '$.predicate_count') <= 16 AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.consumed_at')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.consumed_at')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.consumed_at')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin <= NEW.state_changed_at)
        AND (JSON_VALUE(NEW.delegation_scope_json, '$.allowance_total' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))
            =TRUNCATE((JSON_VALUE(NEW.delegation_scope_json, '$.allowance_total' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)),0)
        AND (JSON_VALUE(NEW.delegation_scope_json, '$.predicate_count' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))
            =TRUNCATE((JSON_VALUE(NEW.delegation_scope_json, '$.predicate_count' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)),0);
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20016,MESSAGE_TEXT='Delegation scope projection is inconsistent'; END IF;
    SELECT (JSON_VALUE(NEW.delegation_scope_json, '$.allowance_total' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))
        INTO allowance FROM dual;
    IF NEW.allowance_reserved>allowance
        OR (NEW.state IN ('active','expired') AND NEW.allowance_reserved>=allowance)
        OR (NEW.state='exhausted' AND NEW.allowance_reserved<>allowance) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20016,MESSAGE_TEXT='Delegation allowance is inconsistent';
    END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (NEW.state IN ('active','exhausted','expired','revoked') AND NEW.terminal_at IS NULL AND NEW.terminal_reason IS NULL)
        OR (NEW.state='closed' AND NEW.active_operation_id IS NULL AND NEW.terminal_at=NEW.state_changed_at
            AND NEW.terminal_reason IN ('run_completed','run_failed','run_cancelled'))
        OR (NEW.state='quarantined' AND NEW.active_operation_id IS NOT NULL AND NEW.terminal_at=NEW.state_changed_at
            AND NEW.terminal_reason='computer_outcome_unknown');
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20016,MESSAGE_TEXT='Delegation terminal projection is inconsistent'; END IF;
END
/
CREATE TRIGGER sequential_delegation_shape_upd BEFORE UPDATE ON agent_run_sequential_delegations FOR EACH ROW
BEGIN
DECLARE valid BIGINT;
DECLARE allowance BIGINT;

    SELECT COUNT(*) INTO valid FROM dual WHERE
        REGEXP_LIKE(NEW.delegation_scope_digest, '^sha256:[0-9a-f]{64}$', 'c')
        AND ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.delegation_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.delegation_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.delegation_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.delegation_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.challenge_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.challenge_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.challenge_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.challenge_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.invocation_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.job_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.job_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.job_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.job_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.run_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.run_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.run_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.run_id AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin IN ('computer.execute.run_delegation_scope.v1','computer.execute.remote_channel.run_scope.v1') AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.schema_version')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.schema_version')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.schema_version')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.delegation_scope_json, '$.schema_version')=1 AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.concurrency')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.concurrency')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.concurrency')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.delegation_scope_json, '$.concurrency')=1 AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.allowance_total')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.allowance_total')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.allowance_total')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.delegation_scope_json, '$.allowance_total') >= 1 AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.allowance_total')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.delegation_scope_json, '$.allowance_total') <= 9007199254740991 AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.predicate_count')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.predicate_count')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.predicate_count')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.delegation_scope_json, '$.predicate_count') >= 1 AND (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.predicate_count')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.delegation_scope_json, '$.predicate_count') <= 16 AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.consumed_at')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.consumed_at')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.consumed_at')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin <= NEW.state_changed_at)
        AND (JSON_VALUE(NEW.delegation_scope_json, '$.allowance_total' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))
            =TRUNCATE((JSON_VALUE(NEW.delegation_scope_json, '$.allowance_total' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)),0)
        AND (JSON_VALUE(NEW.delegation_scope_json, '$.predicate_count' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))
            =TRUNCATE((JSON_VALUE(NEW.delegation_scope_json, '$.predicate_count' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)),0);
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20016,MESSAGE_TEXT='Delegation scope projection is inconsistent'; END IF;
    SELECT (JSON_VALUE(NEW.delegation_scope_json, '$.allowance_total' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))
        INTO allowance FROM dual;
    IF NEW.allowance_reserved>allowance
        OR (NEW.state IN ('active','expired') AND NEW.allowance_reserved>=allowance)
        OR (NEW.state='exhausted' AND NEW.allowance_reserved<>allowance) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20016,MESSAGE_TEXT='Delegation allowance is inconsistent';
    END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (NEW.state IN ('active','exhausted','expired','revoked') AND NEW.terminal_at IS NULL AND NEW.terminal_reason IS NULL)
        OR (NEW.state='closed' AND NEW.active_operation_id IS NULL AND NEW.terminal_at=NEW.state_changed_at
            AND NEW.terminal_reason IN ('run_completed','run_failed','run_cancelled'))
        OR (NEW.state='quarantined' AND NEW.active_operation_id IS NOT NULL AND NEW.terminal_at=NEW.state_changed_at
            AND NEW.terminal_reason='computer_outcome_unknown');
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20016,MESSAGE_TEXT='Delegation terminal projection is inconsistent'; END IF;
END
/
CREATE TRIGGER sequential_delegation_guard_ins BEFORE INSERT ON agent_run_sequential_delegations FOR EACH ROW
BEGIN
DECLARE present BIGINT;
DECLARE moved BIGINT;

    IF FALSE THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20017,MESSAGE_TEXT='Delegation records are durable';
    ELSEIF FALSE THEN
        IF NEW.schema_id<>NEW.schema_id OR NEW.schema_version<>NEW.schema_version
            OR NEW.delegation_id<>NEW.delegation_id OR NEW.challenge_id<>NEW.challenge_id
            OR NEW.invocation_id<>NEW.invocation_id OR NEW.job_id<>NEW.job_id OR NEW.run_id<>NEW.run_id
            OR STRCMP(NEW.delegation_scope_json,NEW.delegation_scope_json)<>0
            OR NEW.delegation_scope_digest<>NEW.delegation_scope_digest
            OR NEW.state IN ('closed','quarantined') OR NEW.revision<>NEW.revision+1
            OR NEW.state_changed_at<NEW.state_changed_at OR NEW.allowance_reserved<NEW.allowance_reserved THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20017,MESSAGE_TEXT='Delegation mutation is incoherent';
        END IF;
    ELSE
        SELECT COUNT(*) INTO present FROM jobs j JOIN runs r ON r.job_id=j.id
        WHERE j.id=NEW.job_id AND r.id=NEW.run_id AND STRCMP(j.job_type,'agent.run.v1')=0
            AND j.state='running' AND r.state='running'
            AND (((CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)='agent.run.sequential.job_metadata.v1'
                AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin) END) IN ('local.cli','local.http'))
                OR ((CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)='agent.run.remote_channel.job_metadata.v1'
                    AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin) END)='remote.channel'
                    AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.initiator.actor_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.initiator.actor_id')) COLLATE utf8mb4_0900_bin) END)=
                        (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.actor_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.actor_id')) COLLATE utf8mb4_0900_bin) END)
                    AND (CAST(JSON_EXTRACT(j.payload_json, '$.initiator.remote_channel') AS JSON) = CAST(JSON_EXTRACT(NEW.delegation_scope_json, '$.remote_channel') AS JSON))))
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END)=NEW.invocation_id
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.delegation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.delegation_id')) COLLATE utf8mb4_0900_bin) END)=NEW.delegation_id
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.delegation_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.delegation_scope_digest')) COLLATE utf8mb4_0900_bin) END)=NEW.delegation_scope_digest
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin) END)=
                (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin) END);
        SELECT COUNT(*) INTO moved FROM moves WHERE run_id=NEW.run_id;
        IF present<>1 OR moved<>0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20017,MESSAGE_TEXT='Delegation requires its exact zero-Move lifecycle';
        END IF;
    END IF;
END
/
CREATE TRIGGER sequential_delegation_guard_upd BEFORE UPDATE ON agent_run_sequential_delegations FOR EACH ROW
BEGIN
DECLARE present BIGINT;
DECLARE moved BIGINT;

    IF FALSE THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20017,MESSAGE_TEXT='Delegation records are durable';
    ELSEIF TRUE THEN
        IF NEW.schema_id<>OLD.schema_id OR NEW.schema_version<>OLD.schema_version
            OR NEW.delegation_id<>OLD.delegation_id OR NEW.challenge_id<>OLD.challenge_id
            OR NEW.invocation_id<>OLD.invocation_id OR NEW.job_id<>OLD.job_id OR NEW.run_id<>OLD.run_id
            OR STRCMP(NEW.delegation_scope_json,OLD.delegation_scope_json)<>0
            OR NEW.delegation_scope_digest<>OLD.delegation_scope_digest
            OR OLD.state IN ('closed','quarantined') OR NEW.revision<>OLD.revision+1
            OR NEW.state_changed_at<OLD.state_changed_at OR NEW.allowance_reserved<OLD.allowance_reserved THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20017,MESSAGE_TEXT='Delegation mutation is incoherent';
        END IF;
    ELSE
        SELECT COUNT(*) INTO present FROM jobs j JOIN runs r ON r.job_id=j.id
        WHERE j.id=NEW.job_id AND r.id=NEW.run_id AND STRCMP(j.job_type,'agent.run.v1')=0
            AND j.state='running' AND r.state='running'
            AND (((CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)='agent.run.sequential.job_metadata.v1'
                AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin) END) IN ('local.cli','local.http'))
                OR ((CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)='agent.run.remote_channel.job_metadata.v1'
                    AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin) END)='remote.channel'
                    AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.initiator.actor_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.initiator.actor_id')) COLLATE utf8mb4_0900_bin) END)=
                        (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.actor_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.actor_id')) COLLATE utf8mb4_0900_bin) END)
                    AND (CAST(JSON_EXTRACT(j.payload_json, '$.initiator.remote_channel') AS JSON) = CAST(JSON_EXTRACT(NEW.delegation_scope_json, '$.remote_channel') AS JSON))))
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END)=NEW.invocation_id
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.delegation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.delegation_id')) COLLATE utf8mb4_0900_bin) END)=NEW.delegation_id
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.delegation_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.delegation_scope_digest')) COLLATE utf8mb4_0900_bin) END)=NEW.delegation_scope_digest
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin) END)=
                (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.delegation_scope_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.delegation_scope_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin) END);
        SELECT COUNT(*) INTO moved FROM moves WHERE run_id=NEW.run_id;
        IF present<>1 OR moved<>0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20017,MESSAGE_TEXT='Delegation requires its exact zero-Move lifecycle';
        END IF;
    END IF;
END
/
CREATE TRIGGER sequential_delegation_guard_del BEFORE DELETE ON agent_run_sequential_delegations FOR EACH ROW
BEGIN
DECLARE present BIGINT;
DECLARE moved BIGINT;

    IF TRUE THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20017,MESSAGE_TEXT='Delegation records are durable';
    ELSEIF FALSE THEN
        IF OLD.schema_id<>OLD.schema_id OR OLD.schema_version<>OLD.schema_version
            OR OLD.delegation_id<>OLD.delegation_id OR OLD.challenge_id<>OLD.challenge_id
            OR OLD.invocation_id<>OLD.invocation_id OR OLD.job_id<>OLD.job_id OR OLD.run_id<>OLD.run_id
            OR STRCMP(OLD.delegation_scope_json,OLD.delegation_scope_json)<>0
            OR OLD.delegation_scope_digest<>OLD.delegation_scope_digest
            OR OLD.state IN ('closed','quarantined') OR OLD.revision<>OLD.revision+1
            OR OLD.state_changed_at<OLD.state_changed_at OR OLD.allowance_reserved<OLD.allowance_reserved THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20017,MESSAGE_TEXT='Delegation mutation is incoherent';
        END IF;
    ELSE
        SELECT COUNT(*) INTO present FROM jobs j JOIN runs r ON r.job_id=j.id
        WHERE j.id=OLD.job_id AND r.id=OLD.run_id AND STRCMP(j.job_type,'agent.run.v1')=0
            AND j.state='running' AND r.state='running'
            AND (((CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)='agent.run.sequential.job_metadata.v1'
                AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin) END) IN ('local.cli','local.http'))
                OR ((CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)='agent.run.remote_channel.job_metadata.v1'
                    AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin) END)='remote.channel'
                    AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.initiator.actor_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.initiator.actor_id')) COLLATE utf8mb4_0900_bin) END)=
                        (CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.delegation_scope_json, '$.actor_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.delegation_scope_json, '$.actor_id')) COLLATE utf8mb4_0900_bin) END)
                    AND (CAST(JSON_EXTRACT(j.payload_json, '$.initiator.remote_channel') AS JSON) = CAST(JSON_EXTRACT(OLD.delegation_scope_json, '$.remote_channel') AS JSON))))
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END)=OLD.invocation_id
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.delegation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.delegation_id')) COLLATE utf8mb4_0900_bin) END)=OLD.delegation_id
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.delegation_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.delegation_scope_digest')) COLLATE utf8mb4_0900_bin) END)=OLD.delegation_scope_digest
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(j.payload_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(j.payload_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin) END)=
                (CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.delegation_scope_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.delegation_scope_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin) END);
        SELECT COUNT(*) INTO moved FROM moves WHERE run_id=OLD.run_id;
        IF present<>1 OR moved<>0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20017,MESSAGE_TEXT='Delegation requires its exact zero-Move lifecycle';
        END IF;
    END IF;
END
/
CREATE TRIGGER sequential_prefix_initialize AFTER INSERT ON agent_run_sequential_delegations FOR EACH ROW
BEGIN
    INSERT INTO agent_run_sequential_move_prefixes(delegation_id,run_id) VALUES (NEW.delegation_id,NEW.run_id);
END
/
CREATE TRIGGER sequential_move_guard_ins BEFORE INSERT ON moves FOR EACH ROW
BEGIN
DECLARE matched BIGINT;
DECLARE target_count BIGINT;
DECLARE prefix_move_count BIGINT;
DECLARE prefix_last_move_state VARCHAR(16);
DECLARE prefix_last_move_id VARCHAR(36);

    SELECT COUNT(*),MAX(move_count),MAX(last_move_state),MAX(last_move_id)
    INTO matched,prefix_move_count,prefix_last_move_state,prefix_last_move_id
    FROM agent_run_sequential_move_prefixes WHERE run_id=CASE WHEN TRUE THEN NEW.run_id ELSE NEW.run_id END;
    IF matched=0 THEN
        IF FALSE AND NEW.run_id<>NEW.run_id THEN
            SELECT COUNT(*) INTO target_count FROM agent_run_sequential_move_prefixes WHERE run_id=NEW.run_id;
            IF target_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Move identity is immutable'; END IF;
        END IF;
    ELSE
        IF FALSE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Moves are durable'; END IF;
        IF TRUE THEN
            IF NEW.sequence<>prefix_move_count+1 OR NEW.state<>'pending'
                OR (prefix_move_count>0 AND prefix_last_move_state<>'completed') THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Move does not extend the completed prefix';
            END IF;
        ELSE
            IF NEW.id<>NEW.id OR NEW.run_id<>NEW.run_id OR NEW.sequence<>NEW.sequence
                OR STRCMP(NEW.move_type,NEW.move_type)<>0
                OR STRCMP(NEW.payload_json,NEW.payload_json)<>0 THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Move identity is immutable';
            END IF;
            IF prefix_last_move_id<>NEW.id OR prefix_last_move_state<>NEW.state
                OR NOT ((NEW.state='pending' AND NEW.state='running')
                    OR (NEW.state='running' AND NEW.state IN ('completed','failed'))) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Move transition is not the live tail';
            END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER sequential_move_guard_upd BEFORE UPDATE ON moves FOR EACH ROW
BEGIN
DECLARE matched BIGINT;
DECLARE target_count BIGINT;
DECLARE prefix_move_count BIGINT;
DECLARE prefix_last_move_state VARCHAR(16);
DECLARE prefix_last_move_id VARCHAR(36);

    SELECT COUNT(*),MAX(move_count),MAX(last_move_state),MAX(last_move_id)
    INTO matched,prefix_move_count,prefix_last_move_state,prefix_last_move_id
    FROM agent_run_sequential_move_prefixes WHERE run_id=CASE WHEN FALSE THEN NEW.run_id ELSE OLD.run_id END;
    IF matched=0 THEN
        IF TRUE AND NEW.run_id<>OLD.run_id THEN
            SELECT COUNT(*) INTO target_count FROM agent_run_sequential_move_prefixes WHERE run_id=NEW.run_id;
            IF target_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Move identity is immutable'; END IF;
        END IF;
    ELSE
        IF FALSE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Moves are durable'; END IF;
        IF FALSE THEN
            IF NEW.sequence<>prefix_move_count+1 OR NEW.state<>'pending'
                OR (prefix_move_count>0 AND prefix_last_move_state<>'completed') THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Move does not extend the completed prefix';
            END IF;
        ELSE
            IF NEW.id<>OLD.id OR NEW.run_id<>OLD.run_id OR NEW.sequence<>OLD.sequence
                OR STRCMP(NEW.move_type,OLD.move_type)<>0
                OR STRCMP(NEW.payload_json,OLD.payload_json)<>0 THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Move identity is immutable';
            END IF;
            IF prefix_last_move_id<>OLD.id OR prefix_last_move_state<>OLD.state
                OR NOT ((OLD.state='pending' AND NEW.state='running')
                    OR (OLD.state='running' AND NEW.state IN ('completed','failed'))) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Move transition is not the live tail';
            END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER sequential_move_guard_del BEFORE DELETE ON moves FOR EACH ROW
BEGIN
DECLARE matched BIGINT;
DECLARE target_count BIGINT;
DECLARE prefix_move_count BIGINT;
DECLARE prefix_last_move_state VARCHAR(16);
DECLARE prefix_last_move_id VARCHAR(36);

    SELECT COUNT(*),MAX(move_count),MAX(last_move_state),MAX(last_move_id)
    INTO matched,prefix_move_count,prefix_last_move_state,prefix_last_move_id
    FROM agent_run_sequential_move_prefixes WHERE run_id=CASE WHEN FALSE THEN OLD.run_id ELSE OLD.run_id END;
    IF matched=0 THEN
        IF FALSE AND OLD.run_id<>OLD.run_id THEN
            SELECT COUNT(*) INTO target_count FROM agent_run_sequential_move_prefixes WHERE run_id=OLD.run_id;
            IF target_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Move identity is immutable'; END IF;
        END IF;
    ELSE
        IF TRUE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Moves are durable'; END IF;
        IF FALSE THEN
            IF OLD.sequence<>prefix_move_count+1 OR OLD.state<>'pending'
                OR (prefix_move_count>0 AND prefix_last_move_state<>'completed') THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Move does not extend the completed prefix';
            END IF;
        ELSE
            IF OLD.id<>OLD.id OR OLD.run_id<>OLD.run_id OR OLD.sequence<>OLD.sequence
                OR STRCMP(OLD.move_type,OLD.move_type)<>0
                OR STRCMP(OLD.payload_json,OLD.payload_json)<>0 THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Move identity is immutable';
            END IF;
            IF prefix_last_move_id<>OLD.id OR prefix_last_move_state<>OLD.state
                OR NOT ((OLD.state='pending' AND OLD.state='running')
                    OR (OLD.state='running' AND OLD.state IN ('completed','failed'))) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20018,MESSAGE_TEXT='Sequential Move transition is not the live tail';
            END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER sequential_move_prefix_update_ins AFTER INSERT ON moves FOR EACH ROW
BEGIN
    IF TRUE THEN
        UPDATE agent_run_sequential_move_prefixes SET move_count=move_count+1,last_move_id=NEW.id,last_move_state=NEW.state
            WHERE run_id=NEW.run_id;
    ELSE
        UPDATE agent_run_sequential_move_prefixes SET last_move_state=NEW.state
            WHERE run_id=NEW.run_id AND last_move_id=NEW.id;
    END IF;
END
/
CREATE TRIGGER sequential_move_prefix_update_upd AFTER UPDATE ON moves FOR EACH ROW
BEGIN
    
IF NOT (NEW.state <=> OLD.state) THEN
IF FALSE THEN
        UPDATE agent_run_sequential_move_prefixes SET move_count=move_count+1,last_move_id=NEW.id,last_move_state=NEW.state
            WHERE run_id=NEW.run_id;
    ELSE
        UPDATE agent_run_sequential_move_prefixes SET last_move_state=NEW.state
            WHERE run_id=NEW.run_id AND last_move_id=NEW.id;
    END IF;
END IF;
END
/
