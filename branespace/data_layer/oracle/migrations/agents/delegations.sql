-- Finite delegation and contiguous Move-prefix projections; no external effect is performed here.
CREATE TABLE agent_run_sequential_delegations (
    schema_id VARCHAR2(256 BYTE) NOT NULL CHECK (schema_id='computer.execute.run_delegation.v1'),
    schema_version NUMBER(1) NOT NULL CHECK (schema_version=1),
    delegation_id VARCHAR2(36 BYTE) PRIMARY KEY,
    challenge_id VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    invocation_id VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    job_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES jobs(id),
    run_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES runs(id),
    delegation_scope_json CLOB NOT NULL CHECK (delegation_scope_json IS JSON STRICT),
    delegation_scope_digest VARCHAR2(71 BYTE) NOT NULL,
    state VARCHAR2(11 BYTE) NOT NULL CHECK (state IN ('active','exhausted','expired','revoked','closed','quarantined')),
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    allowance_reserved NUMBER(19) NOT NULL CHECK (allowance_reserved>=0),
    next_allowance_ordinal NUMBER(19) NOT NULL,
    active_operation_id VARCHAR2(36 BYTE),
    state_changed_at VARCHAR2(24 BYTE) NOT NULL,
    terminal_at VARCHAR2(24 BYTE),
    terminal_reason VARCHAR2(32 BYTE)
        CHECK (terminal_reason IN ('run_completed','run_failed','run_cancelled','computer_outcome_unknown')),
    CHECK (next_allowance_ordinal=allowance_reserved+1)
)
/
CREATE INDEX sequential_delegations_state ON agent_run_sequential_delegations(state,state_changed_at,delegation_id)
/
CREATE TABLE agent_run_sequential_move_prefixes (
    delegation_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES agent_run_sequential_delegations(delegation_id),
    run_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES runs(id),
    move_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (move_count>=0),
    last_move_id VARCHAR2(36 BYTE) UNIQUE REFERENCES moves(id),
    last_move_state VARCHAR2(9 BYTE) CHECK (last_move_state IN ('pending','running','completed','failed','skipped')),
    CHECK ((move_count=0 AND last_move_id IS NULL AND last_move_state IS NULL)
        OR (move_count>0 AND last_move_id IS NOT NULL AND last_move_state IS NOT NULL))
)
/
CREATE TRIGGER sequential_delegation_shape BEFORE INSERT OR UPDATE ON agent_run_sequential_delegations
FOR EACH ROW
DECLARE valid NUMBER; allowance NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid FROM dual WHERE
        REGEXP_LIKE(:NEW.delegation_scope_digest, '^sha256:[0-9a-f]{64}$', 'c')
        AND JSON_EXISTS(:NEW.delegation_scope_json,
            '$?(@.type() == "object" && @.delegation_id.type() == "string" && @.delegation_id == $delegation
                && @.challenge_id.type() == "string" && @.challenge_id == $challenge
                && @.invocation_id.type() == "string" && @.invocation_id == $invocation
                && @.job_id.type() == "string" && @.job_id == $job
                && @.run_id.type() == "string" && @.run_id == $run
                && @.schema_id in ("computer.execute.run_delegation_scope.v1","computer.execute.remote_channel.run_scope.v1")
                && @.schema_version.type() == "number" && @.schema_version == 1
                && @.concurrency.type() == "number" && @.concurrency == 1
                && @.allowance_total.type() == "number" && @.allowance_total >= 1 && @.allowance_total <= 9007199254740991
                && @.predicate_count.type() == "number" && @.predicate_count >= 1 && @.predicate_count <= 16
                && @.consumed_at.type() == "string" && @.consumed_at <= $changed)'
            PASSING :NEW.delegation_id AS "delegation", :NEW.challenge_id AS "challenge",
                :NEW.invocation_id AS "invocation", :NEW.job_id AS "job", :NEW.run_id AS "run",
                :NEW.state_changed_at AS "changed")
        AND JSON_VALUE(:NEW.delegation_scope_json, '$.allowance_total.numberOnly()' RETURNING NUMBER)
            =TRUNC(JSON_VALUE(:NEW.delegation_scope_json, '$.allowance_total.numberOnly()' RETURNING NUMBER))
        AND JSON_VALUE(:NEW.delegation_scope_json, '$.predicate_count.numberOnly()' RETURNING NUMBER)
            =TRUNC(JSON_VALUE(:NEW.delegation_scope_json, '$.predicate_count.numberOnly()' RETURNING NUMBER));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20016,'Delegation scope projection is inconsistent'); END IF;
    SELECT JSON_VALUE(:NEW.delegation_scope_json, '$.allowance_total.numberOnly()' RETURNING NUMBER)
        INTO allowance FROM dual;
    IF :NEW.allowance_reserved>allowance
        OR (:NEW.state IN ('active','expired') AND :NEW.allowance_reserved>=allowance)
        OR (:NEW.state='exhausted' AND :NEW.allowance_reserved<>allowance) THEN
        RAISE_APPLICATION_ERROR(-20016,'Delegation allowance is inconsistent');
    END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (:NEW.state IN ('active','exhausted','expired','revoked') AND :NEW.terminal_at IS NULL AND :NEW.terminal_reason IS NULL)
        OR (:NEW.state='closed' AND :NEW.active_operation_id IS NULL AND :NEW.terminal_at=:NEW.state_changed_at
            AND :NEW.terminal_reason IN ('run_completed','run_failed','run_cancelled'))
        OR (:NEW.state='quarantined' AND :NEW.active_operation_id IS NOT NULL AND :NEW.terminal_at=:NEW.state_changed_at
            AND :NEW.terminal_reason='computer_outcome_unknown');
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20016,'Delegation terminal projection is inconsistent'); END IF;
END;
/
CREATE TRIGGER sequential_delegation_guard BEFORE INSERT OR UPDATE OR DELETE ON agent_run_sequential_delegations
FOR EACH ROW
DECLARE present NUMBER; moved NUMBER;
BEGIN
    IF DELETING THEN
        RAISE_APPLICATION_ERROR(-20017,'Delegation records are durable');
    ELSIF UPDATING THEN
        IF :NEW.schema_id<>:OLD.schema_id OR :NEW.schema_version<>:OLD.schema_version
            OR :NEW.delegation_id<>:OLD.delegation_id OR :NEW.challenge_id<>:OLD.challenge_id
            OR :NEW.invocation_id<>:OLD.invocation_id OR :NEW.job_id<>:OLD.job_id OR :NEW.run_id<>:OLD.run_id
            OR DBMS_LOB.COMPARE(:NEW.delegation_scope_json,:OLD.delegation_scope_json)<>0
            OR :NEW.delegation_scope_digest<>:OLD.delegation_scope_digest
            OR :OLD.state IN ('closed','quarantined') OR :NEW.revision<>:OLD.revision+1
            OR :NEW.state_changed_at<:OLD.state_changed_at OR :NEW.allowance_reserved<:OLD.allowance_reserved THEN
            RAISE_APPLICATION_ERROR(-20017,'Delegation mutation is incoherent');
        END IF;
    ELSE
        SELECT COUNT(*) INTO present FROM jobs j JOIN runs r ON r.job_id=j.id
        WHERE j.id=:NEW.job_id AND r.id=:NEW.run_id AND DBMS_LOB.COMPARE(j.job_type,'agent.run.v1')=0
            AND j.state='running' AND r.state='running'
            AND ((JSON_VALUE(j.payload_json,'$.schema_id.stringOnly()')='agent.run.sequential.job_metadata.v1'
                AND JSON_VALUE(:NEW.delegation_scope_json,'$.command_origin.stringOnly()') IN ('local.cli','local.http'))
                OR (JSON_VALUE(j.payload_json,'$.schema_id.stringOnly()')='agent.run.remote_channel.job_metadata.v1'
                    AND JSON_VALUE(:NEW.delegation_scope_json,'$.command_origin.stringOnly()')='remote.channel'
                    AND JSON_VALUE(j.payload_json,'$.initiator.actor_id.stringOnly()')=
                        JSON_VALUE(:NEW.delegation_scope_json,'$.actor_id.stringOnly()')
                    AND JSON_EQUAL(JSON_QUERY(j.payload_json,'$.initiator.remote_channel' RETURNING CLOB),
                        JSON_QUERY(:NEW.delegation_scope_json,'$.remote_channel' RETURNING CLOB))))
            AND JSON_VALUE(j.payload_json,'$.invocation_id.stringOnly()')=:NEW.invocation_id
            AND JSON_VALUE(j.payload_json,'$.delegation_id.stringOnly()')=:NEW.delegation_id
            AND JSON_VALUE(j.payload_json,'$.delegation_scope_digest.stringOnly()')=:NEW.delegation_scope_digest
            AND JSON_VALUE(j.payload_json,'$.plan_commitment.stringOnly()')=
                JSON_VALUE(:NEW.delegation_scope_json,'$.plan_commitment.stringOnly()');
        SELECT COUNT(*) INTO moved FROM moves WHERE run_id=:NEW.run_id;
        IF present<>1 OR moved<>0 THEN
            RAISE_APPLICATION_ERROR(-20017,'Delegation requires its exact zero-Move lifecycle');
        END IF;
    END IF;
END;
/
CREATE TRIGGER sequential_prefix_initialize AFTER INSERT ON agent_run_sequential_delegations
FOR EACH ROW
BEGIN
    INSERT INTO agent_run_sequential_move_prefixes(delegation_id,run_id) VALUES (:NEW.delegation_id,:NEW.run_id);
END;
/
CREATE TRIGGER sequential_move_guard BEFORE INSERT OR DELETE OR UPDATE ON moves
FOR EACH ROW
DECLARE prefix agent_run_sequential_move_prefixes%ROWTYPE; matched NUMBER:=1; target_count NUMBER;
BEGIN
    IF UPDATING AND NOT (UPDATING('ID') OR UPDATING('RUN_ID') OR UPDATING('SEQUENCE') OR UPDATING('MOVE_TYPE') OR UPDATING('PAYLOAD_JSON') OR UPDATING('STATE')) THEN RETURN; END IF;
    BEGIN
        IF INSERTING THEN
            SELECT * INTO prefix FROM agent_run_sequential_move_prefixes WHERE run_id=:NEW.run_id;
        ELSE
            SELECT * INTO prefix FROM agent_run_sequential_move_prefixes WHERE run_id=:OLD.run_id;
        END IF;
    EXCEPTION WHEN NO_DATA_FOUND THEN matched:=0;
    END;
    IF matched=0 THEN
        IF UPDATING AND :NEW.run_id<>:OLD.run_id THEN
            SELECT COUNT(*) INTO target_count FROM agent_run_sequential_move_prefixes WHERE run_id=:NEW.run_id;
            IF target_count<>0 THEN RAISE_APPLICATION_ERROR(-20018,'Sequential Move identity is immutable'); END IF;
        END IF;
    ELSE
        IF DELETING THEN RAISE_APPLICATION_ERROR(-20018,'Sequential Moves are durable'); END IF;
        IF INSERTING THEN
            IF :NEW.sequence<>prefix.move_count+1 OR :NEW.state<>'pending'
                OR (prefix.move_count>0 AND prefix.last_move_state<>'completed') THEN
                RAISE_APPLICATION_ERROR(-20018,'Sequential Move does not extend the completed prefix');
            END IF;
        ELSE
            IF :NEW.id<>:OLD.id OR :NEW.run_id<>:OLD.run_id OR :NEW.sequence<>:OLD.sequence
                OR DBMS_LOB.COMPARE(:NEW.move_type,:OLD.move_type)<>0
                OR DBMS_LOB.COMPARE(:NEW.payload_json,:OLD.payload_json)<>0 THEN
                RAISE_APPLICATION_ERROR(-20018,'Sequential Move identity is immutable');
            END IF;
            IF prefix.last_move_id<>:OLD.id OR prefix.last_move_state<>:OLD.state
                OR NOT ((:OLD.state='pending' AND :NEW.state='running')
                    OR (:OLD.state='running' AND :NEW.state IN ('completed','failed'))) THEN
                RAISE_APPLICATION_ERROR(-20018,'Sequential Move transition is not the live tail');
            END IF;
        END IF;
    END IF;
END;
/
CREATE TRIGGER sequential_move_prefix_update AFTER INSERT OR UPDATE OF state ON moves
FOR EACH ROW
BEGIN
    IF INSERTING THEN
        UPDATE agent_run_sequential_move_prefixes SET move_count=move_count+1,last_move_id=:NEW.id,last_move_state=:NEW.state
            WHERE run_id=:NEW.run_id;
    ELSE
        UPDATE agent_run_sequential_move_prefixes SET last_move_state=:NEW.state
            WHERE run_id=:NEW.run_id AND last_move_id=:NEW.id;
    END IF;
END;
/
