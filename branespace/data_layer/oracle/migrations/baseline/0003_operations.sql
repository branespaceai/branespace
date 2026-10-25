-- Rebuildable operational facts; canonical events and typed relations retain authority.
CREATE TABLE operational_failures (
    failure_id VARCHAR2(512 BYTE) PRIMARY KEY REFERENCES branes(id),
    problem_key VARCHAR2(512 BYTE) NOT NULL,
    active NUMBER(1) NOT NULL CHECK (active IN (0,1)),
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT)
)
/
CREATE UNIQUE INDEX operational_active_key ON operational_failures (
    CASE WHEN active=1 THEN problem_key END
)
/
CREATE INDEX operational_active_page ON operational_failures(active,failure_id)
/
CREATE INDEX operational_problem_history ON operational_failures(problem_key,event_sequence DESC)
/
CREATE INDEX operational_latest_event ON operational_failures(event_sequence)
/
CREATE TABLE operational_failure_observations (
    receipt_id VARCHAR2(512 BYTE) PRIMARY KEY,
    event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT)
)
/
CREATE TABLE operational_failure_requests (
    request_id VARCHAR2(512 BYTE) PRIMARY KEY,
    failure_id VARCHAR2(512 BYTE) NOT NULL REFERENCES branes(id),
    event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT)
)
/
CREATE TABLE operational_failure_projection (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    event_sequence NUMBER(19) DEFAULT 0 NOT NULL CHECK (event_sequence>=0),
    episode_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (episode_count>=0),
    active_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (active_count>=0),
    observation_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (observation_count>=0),
    request_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (request_count>=0)
)
/
INSERT INTO operational_failure_projection(singleton) VALUES (1)
/
CREATE INDEX operational_event_watermark ON events(source,sequence)
/
-- Local-operator inbox; no managed-recipient delivery is admitted.
CREATE TABLE notifications (
    notification_id VARCHAR2(256 BYTE) PRIMARY KEY REFERENCES branes(id),
    source_kind VARCHAR2(6 BYTE) NOT NULL CHECK (source_kind IN ('kernel','plugin')),
    source_id VARCHAR2(256 BYTE) NOT NULL,
    source_key VARCHAR2(128 BYTE) NOT NULL,
    source_scope CLOB NOT NULL,
    release_id CLOB NOT NULL,
    title VARCHAR2(160 CHAR) NOT NULL,
    body CLOB NOT NULL,
    severity VARCHAR2(7 BYTE) NOT NULL CHECK (severity IN ('info','success','warning','error')),
    evidence_json CLOB NOT NULL CHECK (evidence_json IS JSON STRICT),
    published_event_sequence NUMBER(19) NOT NULL UNIQUE REFERENCES events(sequence),
    UNIQUE (source_kind,source_id,source_key)
)
/
CREATE TABLE notification_attention (
    notification_id VARCHAR2(256 BYTE) PRIMARY KEY REFERENCES notifications(notification_id),
    recipient_scope VARCHAR2(14 BYTE) NOT NULL CHECK (recipient_scope='local.operator'),
    read_event_sequence NUMBER(19) REFERENCES events(sequence),
    dismissed_event_sequence NUMBER(19) REFERENCES events(sequence),
    revision NUMBER(1) NOT NULL CHECK (revision BETWEEN 1 AND 3),
    last_event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    CHECK (dismissed_event_sequence IS NULL OR read_event_sequence IS NOT NULL),
    CHECK (read_event_sequence IS NULL OR read_event_sequence<=last_event_sequence),
    CHECK (dismissed_event_sequence IS NULL OR dismissed_event_sequence=last_event_sequence)
)
/
CREATE INDEX notification_inbox_idx ON notification_attention (
    CASE WHEN dismissed_event_sequence IS NULL THEN notification_id END
)
/
CREATE INDEX notification_unread_idx ON notification_attention (
    CASE WHEN read_event_sequence IS NULL AND dismissed_event_sequence IS NULL THEN notification_id END
)
/
CREATE INDEX notification_last_event_idx ON notification_attention(last_event_sequence)
/
CREATE TABLE notification_projection (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    event_sequence NUMBER(19) DEFAULT 0 NOT NULL CHECK (event_sequence>=0),
    notice_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (notice_count>=0),
    inbox_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (inbox_count>=0),
    unread_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (unread_count>=0)
)
/
INSERT INTO notification_projection(singleton) VALUES (1)
/
-- Current registration pointer, reconciled against immutable event history.
CREATE TABLE external_authorization_registration_slots (
    slot_digest VARCHAR2(71 BYTE) PRIMARY KEY,
    revision NUMBER(19) NOT NULL CHECK (revision>=1),
    registration_id VARCHAR2(36 BYTE),
    record_digest VARCHAR2(71 BYTE),
    last_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    CHECK ((registration_id IS NULL AND record_digest IS NULL)
        OR (registration_id IS NOT NULL AND record_digest IS NOT NULL))
)
/
CREATE UNIQUE INDEX authorization_registration_identity ON events (
    CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration.published'
        THEN JSON_VALUE(payload_json, '$.registration_id.stringOnly()' RETURNING VARCHAR2(36)) END
)
/
-- Native tool projections; kernel replay supplies authority from canonical events.
CREATE TABLE agent_tool_operation_approvals (
    approval_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    run_id VARCHAR2(36 BYTE) NOT NULL REFERENCES runs(id),
    source_model_move_id VARCHAR2(36 BYTE) NOT NULL REFERENCES moves(id),
    state VARCHAR2(11 BYTE) NOT NULL CHECK (state IN ('prepared','approved','consumed','denied','expired','invalidated')),
    revision NUMBER(1) NOT NULL CHECK (revision BETWEEN 1 AND 3),
    record_digest VARCHAR2(71 BYTE) NOT NULL,
    record_json CLOB NOT NULL CHECK (record_json IS JSON STRICT),
    source_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id)
)
/
CREATE UNIQUE INDEX tool_one_pending_approval ON agent_tool_operation_approvals (
    CASE WHEN state IN ('prepared','approved') THEN run_id END
)
/
CREATE TRIGGER tool_approval_projection BEFORE INSERT OR UPDATE ON agent_tool_operation_approvals
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid FROM dual
    WHERE JSON_EXISTS(:NEW.record_json,
        '$?(@.type() == "object" && @.schema_version.type() == "number" && @.schema_version == 1
            && @.schema_id in ("agent.run.tool_operation_approval.v1", "agent.run.tool_delegated_operation_approval.v1",
                "agent.run.tool_remembered_operation_approval.v1", "agent.run.remote_tool_operation_approval.v1",
                "agent.run.typed_tool_remembered_operation_approval.v1")
            && @.approval_id.type() == "string" && @.approval_id == $approval
            && @.run_id.type() == "string" && @.run_id == $run
            && @.source_model_move_id.type() == "string" && @.source_model_move_id == $move
            && @.state.type() == "string" && @.state == $state
            && @.revision.type() == "number" && @.revision == $revision)'
        PASSING :NEW.approval_id AS "approval", :NEW.run_id AS "run",
            :NEW.source_model_move_id AS "move", :NEW.state AS "state", :NEW.revision AS "revision");
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20015,'Tool approval projection is inconsistent'); END IF;
END;
/
CREATE TABLE agent_tool_remote_sources (
    source_brane_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    state VARCHAR2(8 BYTE) NOT NULL CHECK (state IN ('active','disabled','deleted')),
    content_json CLOB NOT NULL CHECK (content_json IS JSON STRICT),
    content_digest VARCHAR2(71 BYTE) NOT NULL,
    connection_id VARCHAR2(37 BYTE) NOT NULL REFERENCES connections(connection_id),
    connection_created_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    source_binding_digest VARCHAR2(71 BYTE) NOT NULL,
    source_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id)
)
/
CREATE UNIQUE INDEX tool_invocation_reservation ON events (
    CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN JSON_VALUE(payload_json, '$.run_id.stringOnly()' RETURNING VARCHAR2(36)) END,
    CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN JSON_VALUE(payload_json, '$.call_ordinal.numberOnly()' RETURNING NUMBER) END
)
/
CREATE UNIQUE INDEX tool_invocation_identity ON events (
    CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN JSON_VALUE(payload_json, '$.invocation_id.stringOnly()' RETURNING VARCHAR2(36)) END
)
/
CREATE UNIQUE INDEX tool_approval_consumption ON events (
    CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN JSON_VALUE(payload_json, '$.record.approved_record.approval_id.stringOnly()' RETURNING VARCHAR2(36)) END
)
/
-- Native direct and finite-Run execution metadata. Canonical events remain authoritative.
CREATE TABLE computer_supervised_challenges (
    schema_id VARCHAR2(256 BYTE) NOT NULL,
    challenge_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY,
    profile_id VARCHAR2(256 BYTE) NOT NULL,
    state VARCHAR2(256 BYTE) NOT NULL CHECK (state IN ('prepared','approved','consumed','expired','invalidated')),
    actor_id VARCHAR2(256 BYTE) NOT NULL,
    command_name VARCHAR2(256 BYTE) NOT NULL,
    command_origin VARCHAR2(256 BYTE) NOT NULL,
    authority_scope CLOB NOT NULL,
    presenter_id VARCHAR2(256 BYTE) NOT NULL,
    approval_method VARCHAR2(256 BYTE) NOT NULL,
    host_generation_id VARCHAR2(36 BYTE) NOT NULL,
    resource_reference VARCHAR2(36 BYTE) NOT NULL,
    physical_resource_lock_id VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(physical_resource_lock_id, '^sha256:[0-9a-f]{64}$', 'c')),
    binding_digest VARCHAR2(71 BYTE) NOT NULL,
    policy_digest VARCHAR2(71 BYTE) NOT NULL,
    limits_digest VARCHAR2(71 BYTE) NOT NULL,
    plan_commitment VARCHAR2(76 BYTE) NOT NULL,
    fingerprint VARCHAR2(16 BYTE) NOT NULL,
    request_schema_id VARCHAR2(256 BYTE) NOT NULL,
    warning_id VARCHAR2(256 BYTE) NOT NULL,
    issued_at VARCHAR2(24 BYTE) NOT NULL,
    expires_at VARCHAR2(24 BYTE) NOT NULL,
    state_changed_at VARCHAR2(24 BYTE) NOT NULL,
    approved_at VARCHAR2(24 BYTE),
    consumed_at VARCHAR2(24 BYTE),
    authority_id VARCHAR2(36 BYTE),
    operation_id VARCHAR2(36 BYTE),
    invalidation_code VARCHAR2(256 BYTE)
)
/
CREATE TABLE computer_supervised_authorities (
    schema_id VARCHAR2(256 BYTE) NOT NULL,
    authority_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY,
    authority_form VARCHAR2(256 BYTE) NOT NULL,
    actor_id VARCHAR2(256 BYTE) NOT NULL,
    command_origin VARCHAR2(256 BYTE) NOT NULL,
    authority_scope CLOB NOT NULL,
    presenter_id VARCHAR2(256 BYTE) NOT NULL,
    approval_method VARCHAR2(256 BYTE) NOT NULL,
    challenge_id VARCHAR2(36 BYTE) NOT NULL,
    operation_id VARCHAR2(36 BYTE) NOT NULL,
    host_generation_id VARCHAR2(36 BYTE) NOT NULL,
    binding_digest VARCHAR2(71 BYTE) NOT NULL,
    policy_digest VARCHAR2(71 BYTE) NOT NULL,
    limits_digest VARCHAR2(71 BYTE) NOT NULL,
    plan_commitment VARCHAR2(76 BYTE) NOT NULL,
    approved_at VARCHAR2(24 BYTE) NOT NULL,
    consumed_at VARCHAR2(24 BYTE) NOT NULL,
    expires_at VARCHAR2(24 BYTE) NOT NULL,
    authority_digest VARCHAR2(71 BYTE) NOT NULL
)
/
CREATE TABLE computer_execution_operations (
    schema_id VARCHAR2(256 BYTE) NOT NULL,
    operation_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY,
    profile_id VARCHAR2(256 BYTE) NOT NULL,
    state VARCHAR2(256 BYTE) NOT NULL CHECK (state IN ('intent_recorded','terminal_recorded')),
    actor_id VARCHAR2(256 BYTE) NOT NULL,
    command_name VARCHAR2(256 BYTE) NOT NULL,
    command_origin VARCHAR2(256 BYTE) NOT NULL,
    authority_scope CLOB NOT NULL,
    challenge_id VARCHAR2(36 BYTE) NOT NULL,
    authority_id VARCHAR2(36 BYTE) NOT NULL,
    authority_digest VARCHAR2(71 BYTE) NOT NULL,
    binding_digest VARCHAR2(71 BYTE) NOT NULL,
    policy_digest VARCHAR2(71 BYTE) NOT NULL,
    limits_digest VARCHAR2(71 BYTE) NOT NULL,
    plan_commitment VARCHAR2(76 BYTE) NOT NULL,
    physical_resource_lock_id VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(physical_resource_lock_id, '^sha256:[0-9a-f]{64}$', 'c')),
    request_schema_id VARCHAR2(256 BYTE) NOT NULL,
    warning_id VARCHAR2(256 BYTE) NOT NULL,
    http_idempotency_request_digest VARCHAR2(71 BYTE),
    intent_event_id VARCHAR2(36 BYTE) NOT NULL,
    terminal_event_id VARCHAR2(36 BYTE),
    provider_outcome VARCHAR2(256 BYTE),
    created_at VARCHAR2(24 BYTE) NOT NULL,
    updated_at VARCHAR2(24 BYTE) NOT NULL
)
/
CREATE TABLE agent_run_sequential_computer_operations (
    schema_id VARCHAR2(256 BYTE) NOT NULL,
    schema_version NUMBER(19) NOT NULL CHECK (schema_version = 1),
    operation_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY,
    invocation_id VARCHAR2(36 BYTE) NOT NULL,
    job_id VARCHAR2(36 BYTE) NOT NULL,
    run_id VARCHAR2(36 BYTE) NOT NULL,
    move_id VARCHAR2(36 BYTE) NOT NULL,
    move_sequence NUMBER(19) NOT NULL CHECK (move_sequence > 0),
    delegation_id VARCHAR2(36 BYTE) NOT NULL,
    delegation_scope_digest VARCHAR2(71 BYTE) NOT NULL,
    allowance_ordinal NUMBER(19) NOT NULL CHECK (allowance_ordinal > 0),
    physical_resource_lock_id VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(physical_resource_lock_id, '^sha256:[0-9a-f]{64}$', 'c')),
    binding_digest VARCHAR2(71 BYTE) NOT NULL,
    policy_digest VARCHAR2(71 BYTE) NOT NULL,
    limits_digest VARCHAR2(71 BYTE) NOT NULL,
    plan_commitment VARCHAR2(76 BYTE) NOT NULL,
    operation_request_commitment VARCHAR2(76 BYTE) NOT NULL,
    state VARCHAR2(256 BYTE) NOT NULL CHECK (state IN ('intent_recorded','terminal_recorded')),
    intent_event_id VARCHAR2(36 BYTE) NOT NULL,
    terminal_event_id VARCHAR2(36 BYTE),
    provider_outcome VARCHAR2(256 BYTE),
    created_at VARCHAR2(24 BYTE) NOT NULL,
    updated_at VARCHAR2(24 BYTE) NOT NULL
)
/
CREATE TABLE computer_execution_physical_resource_reservations (
    physical_resource_lock_id VARCHAR2(71 BYTE) NOT NULL PRIMARY KEY,
    operation_schema_id VARCHAR2(256 BYTE) NOT NULL,
    operation_id VARCHAR2(36 BYTE) NOT NULL,
    reserved_at VARCHAR2(24 BYTE) NOT NULL
)
/
CREATE INDEX computer_direct_state ON computer_execution_operations(state,created_at,operation_id)
/
CREATE INDEX computer_run_state ON agent_run_sequential_computer_operations(state,created_at,operation_id)
/
CREATE INDEX computer_direct_intent ON computer_execution_operations(intent_event_id)
/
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
-- Native shared challenge custody for the existing ADR-123/125/159 profiles.
CREATE TABLE agent_run_sequential_supervised_challenges (
    schema_id VARCHAR2(256 BYTE) NOT NULL,
    schema_version NUMBER(19) NOT NULL,
    challenge_id VARCHAR2(36 BYTE) PRIMARY KEY,
    invocation_id VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    execution_profile VARCHAR2(256 BYTE) NOT NULL,
    state VARCHAR2(256 BYTE) NOT NULL,
    actor_id VARCHAR2(256 BYTE) NOT NULL,
    command_name VARCHAR2(256 BYTE) NOT NULL,
    command_origin VARCHAR2(256 BYTE) NOT NULL,
    authority_scope CLOB NOT NULL,
    presenter_id VARCHAR2(256 BYTE) NOT NULL,
    approval_method VARCHAR2(256 BYTE) NOT NULL,
    warning_id VARCHAR2(256 BYTE) NOT NULL,
    presenter_nonce VARCHAR2(43 BYTE) NOT NULL UNIQUE,
    presenter_session_id VARCHAR2(36 BYTE),
    host_generation_id VARCHAR2(36 BYTE) NOT NULL,
    agent_provider_id CLOB NOT NULL,
    agent_provider_plugin_id CLOB NOT NULL,
    agent_runtime_artifact_revision VARCHAR2(71 BYTE) NOT NULL,
    model_provider_id CLOB NOT NULL,
    model_provider_plugin_id CLOB NOT NULL,
    model_id CLOB NOT NULL,
    model_provider_class VARCHAR2(256 BYTE) NOT NULL,
    model_data_egress_class VARCHAR2(256 BYTE) NOT NULL,
    memory_mode VARCHAR2(256 BYTE) NOT NULL,
    memory_plugin_id CLOB,
    memory_recall_provider_id CLOB,
    memory_observe_provider_id CLOB,
    memory_scope_id CLOB,
    resource_reference VARCHAR2(36 BYTE) NOT NULL,
    resource_descriptor_digest VARCHAR2(71 BYTE) NOT NULL,
    principal_class VARCHAR2(256 BYTE) NOT NULL,
    agent_binding_digest VARCHAR2(71 BYTE) NOT NULL,
    computer_binding_digest VARCHAR2(71 BYTE) NOT NULL,
    physical_resource_lock_id VARCHAR2(71 BYTE) NOT NULL,
    policy_digest VARCHAR2(71 BYTE) NOT NULL,
    limits_digest VARCHAR2(71 BYTE) NOT NULL,
    predicate_count NUMBER(19) NOT NULL,
    computer_output_flow_id VARCHAR2(256 BYTE) NOT NULL,
    concurrency NUMBER(19) NOT NULL,
    plan_commitment VARCHAR2(76 BYTE) NOT NULL UNIQUE,
    fingerprint VARCHAR2(16 BYTE) NOT NULL,
    request_schema_id VARCHAR2(256 BYTE) NOT NULL,
    computer_allowance NUMBER(19) NOT NULL,
    delegation_lifetime_seconds NUMBER(19) NOT NULL,
    issued_at VARCHAR2(24 BYTE) NOT NULL,
    expires_at VARCHAR2(24 BYTE) NOT NULL,
    state_changed_at VARCHAR2(24 BYTE) NOT NULL,
    approved_at VARCHAR2(24 BYTE),
    consumed_at VARCHAR2(24 BYTE),
    job_id VARCHAR2(36 BYTE) UNIQUE REFERENCES jobs(id) DEFERRABLE INITIALLY DEFERRED,
    run_id VARCHAR2(36 BYTE) UNIQUE REFERENCES runs(id) DEFERRABLE INITIALLY DEFERRED,
    delegation_id VARCHAR2(36 BYTE) UNIQUE REFERENCES agent_run_sequential_delegations(delegation_id) DEFERRABLE INITIALLY DEFERRED,
    invalidation_code VARCHAR2(256 BYTE),
    response_construction_json CLOB,
    response_construction_display_digest VARCHAR2(71 BYTE),
    remote_channel_json CLOB
)
/
CREATE INDEX sequential_challenge_expiry ON agent_run_sequential_supervised_challenges(state,expires_at,challenge_id)
/
CREATE INDEX direct_challenge_expiry ON computer_supervised_challenges(state,expires_at,challenge_id)
/
CREATE TRIGGER sequential_challenge_shape BEFORE INSERT OR UPDATE ON agent_run_sequential_supervised_challenges
FOR EACH ROW
DECLARE
    valid NUMBER;
    FUNCTION utf8_length(value CLOB) RETURN NUMBER IS
        offset_chars NUMBER:=1; result_bytes NUMBER:=0; piece VARCHAR2(32767);
    BEGIN
        IF value IS NULL THEN RETURN NULL; END IF;
        WHILE offset_chars<=DBMS_LOB.GETLENGTH(value) LOOP
            piece:=DBMS_LOB.SUBSTR(value,4000,offset_chars);
            result_bytes:=result_bytes+UTL_RAW.LENGTH(UTL_I18N.STRING_TO_RAW(piece,'AL32UTF8'));
            IF result_bytes>262144 THEN RETURN result_bytes; END IF;
            -- CLOB offsets count UCS2 units, including both units of a supplementary character.
            offset_chars:=offset_chars+LENGTH2(piece);
        END LOOP;
        RETURN result_bytes;
    END;
BEGIN
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((:NEW.schema_id IN ('agent.run.supervised_challenge.sequential_trusted_host.v1',
                'agent.run.remote_channel.supervised_challenge.v1') AND :NEW.schema_version=1
            AND :NEW.warning_id='agent.run.warning.trusted_host_delegation.v1'
            AND :NEW.response_construction_json IS NULL AND :NEW.response_construction_display_digest IS NULL
            AND (:NEW.invalidation_code IS NULL OR :NEW.invalidation_code<>'response_construction_changed'))
        OR (:NEW.schema_id='agent.run.supervised_challenge.sequential_trusted_host.v2' AND :NEW.schema_version=2
            AND :NEW.warning_id='agent.run.warning.trusted_host_delegation.v2'
            AND :NEW.response_construction_json IS NOT NULL
            AND JSON_EXISTS(:NEW.response_construction_json,'$?(@.type() == "object")')
            AND REGEXP_LIKE(:NEW.response_construction_display_digest,'^sha256:[0-9a-f]{64}$','c')))
        AND ((:NEW.command_origin IN ('local.cli','local.http') AND :NEW.actor_id='local.node.operator'
                AND :NEW.schema_id<>'agent.run.remote_channel.supervised_challenge.v1' AND :NEW.remote_channel_json IS NULL)
            OR (:NEW.command_origin='remote.channel' AND REGEXP_LIKE(:NEW.actor_id,'^remote\.channel:[0-9a-f]{64}$','c')
                AND :NEW.schema_id='agent.run.remote_channel.supervised_challenge.v1'
                AND JSON_EXISTS(:NEW.remote_channel_json,'$?(@.type() == "object" && @.host_generation.type() == "string")')
                AND JSON_VALUE(:NEW.remote_channel_json,'$.host_generation.stringOnly()')=:NEW.host_generation_id))
        AND ((:NEW.command_origin IN ('local.cli','local.http') AND :NEW.presenter_session_id IS NULL
                AND :NEW.presenter_id='agent.run.presenter.local_cli_controlling_tty.v1'
                AND :NEW.approval_method='agent.run.approval.controlling_tty_exact_phrase.v1')
            OR (:NEW.command_origin='local.http' AND :NEW.presenter_session_id IS NOT NULL
                AND :NEW.presenter_id='agent.run.presenter.local_web_shell.v1'
                AND :NEW.approval_method='agent.run.approval.local_web_shell_explicit_action.v1')
            OR (:NEW.command_origin='remote.channel' AND :NEW.presenter_session_id IS NOT NULL
                AND :NEW.presenter_id='agent.run.presenter.remote_channel.v1'
                AND :NEW.approval_method='exact_remote_channel_control'))
        AND ((:NEW.memory_mode='disabled' AND :NEW.memory_plugin_id IS NULL AND :NEW.memory_recall_provider_id IS NULL
                AND :NEW.memory_observe_provider_id IS NULL AND :NEW.memory_scope_id IS NULL)
            OR (:NEW.memory_mode='bound' AND :NEW.memory_plugin_id IS NOT NULL AND :NEW.memory_recall_provider_id IS NOT NULL
                AND :NEW.memory_observe_provider_id IS NOT NULL AND :NEW.memory_scope_id IS NOT NULL))
        AND :NEW.command_name='kernel.agent_runs.invoke'
        AND :NEW.request_schema_id<>'agent.run.contextual.request.v1'
        AND REGEXP_LIKE(:NEW.presenter_nonce,'^[A-Za-z0-9_-]{43}$','c')
        AND REGEXP_LIKE(:NEW.plan_commitment,'^hmac-sha256:[0-9a-f]{64}$','c')
        AND :NEW.fingerprint=SUBSTR(:NEW.plan_commitment,13,16)
        AND (:NEW.invalidation_code IS NULL OR :NEW.invalidation_code IN ('expired','generation_changed',
            'agent_binding_changed','computer_binding_changed','policy_changed','limits_changed','predicate_changed',
            'presenter_denied','replaced','memory_owner_unavailable','response_construction_changed'))
        AND :NEW.state IN ('prepared','approved','consumed','expired','invalidated')
        AND :NEW.predicate_count BETWEEN 1 AND 16 AND :NEW.concurrency=1
        AND :NEW.computer_allowance BETWEEN 1 AND 9007199254740991
        AND :NEW.delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991
        AND :NEW.state_changed_at>=:NEW.issued_at AND :NEW.issued_at<:NEW.expires_at;
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20019,'Run challenge projection is inconsistent'); END IF;
    IF :NEW.response_construction_json IS NOT NULL
        AND utf8_length(:NEW.response_construction_json) NOT BETWEEN 2 AND 262144 THEN
        RAISE_APPLICATION_ERROR(-20019,'Run challenge display exceeds its contract');
    END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (:NEW.state='prepared' AND :NEW.state_changed_at=:NEW.issued_at AND :NEW.approved_at IS NULL AND :NEW.consumed_at IS NULL
            AND :NEW.job_id IS NULL AND :NEW.run_id IS NULL AND :NEW.delegation_id IS NULL AND :NEW.invalidation_code IS NULL)
        OR (:NEW.state='approved' AND :NEW.approved_at=:NEW.state_changed_at AND :NEW.approved_at<:NEW.expires_at
            AND :NEW.consumed_at IS NULL AND :NEW.job_id IS NULL AND :NEW.run_id IS NULL
            AND :NEW.delegation_id IS NULL AND :NEW.invalidation_code IS NULL)
        OR (:NEW.state='consumed' AND :NEW.consumed_at=:NEW.state_changed_at AND :NEW.approved_at<=:NEW.consumed_at
            AND :NEW.consumed_at<:NEW.expires_at AND :NEW.job_id IS NOT NULL AND :NEW.run_id IS NOT NULL
            AND :NEW.delegation_id IS NOT NULL AND :NEW.invalidation_code IS NULL)
        OR (:NEW.state='expired' AND :NEW.state_changed_at>=:NEW.expires_at AND :NEW.consumed_at IS NULL
            AND :NEW.job_id IS NULL AND :NEW.run_id IS NULL AND :NEW.delegation_id IS NULL
            AND :NEW.invalidation_code='expired' AND (:NEW.approved_at IS NULL OR :NEW.approved_at<=:NEW.state_changed_at))
        OR (:NEW.state='invalidated' AND :NEW.consumed_at IS NULL AND :NEW.job_id IS NULL AND :NEW.run_id IS NULL
            AND :NEW.delegation_id IS NULL AND :NEW.invalidation_code IS NOT NULL AND :NEW.invalidation_code<>'expired'
            AND :NEW.state_changed_at<:NEW.expires_at AND (:NEW.approved_at IS NULL OR :NEW.approved_at<=:NEW.state_changed_at)
            AND (:NEW.invalidation_code<>'memory_owner_unavailable' OR :NEW.memory_mode='bound'));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20019,'Run challenge state is inconsistent'); END IF;
END;
/
CREATE TRIGGER sequential_challenge_transition BEFORE UPDATE ON agent_run_sequential_supervised_challenges
FOR EACH ROW
DECLARE present NUMBER;
BEGIN
    IF (:NEW.schema_id<>:OLD.schema_id OR (:NEW.schema_id IS NULL AND :OLD.schema_id IS NOT NULL)
            OR (:NEW.schema_id IS NOT NULL AND :OLD.schema_id IS NULL))
        OR (:NEW.schema_version<>:OLD.schema_version OR (:NEW.schema_version IS NULL AND :OLD.schema_version IS NOT NULL)
            OR (:NEW.schema_version IS NOT NULL AND :OLD.schema_version IS NULL))
        OR (:NEW.challenge_id<>:OLD.challenge_id OR (:NEW.challenge_id IS NULL AND :OLD.challenge_id IS NOT NULL)
            OR (:NEW.challenge_id IS NOT NULL AND :OLD.challenge_id IS NULL))
        OR (:NEW.invocation_id<>:OLD.invocation_id OR (:NEW.invocation_id IS NULL AND :OLD.invocation_id IS NOT NULL)
            OR (:NEW.invocation_id IS NOT NULL AND :OLD.invocation_id IS NULL))
        OR (:NEW.execution_profile<>:OLD.execution_profile OR (:NEW.execution_profile IS NULL AND :OLD.execution_profile IS NOT NULL)
            OR (:NEW.execution_profile IS NOT NULL AND :OLD.execution_profile IS NULL))
        OR (:NEW.actor_id<>:OLD.actor_id OR (:NEW.actor_id IS NULL AND :OLD.actor_id IS NOT NULL)
            OR (:NEW.actor_id IS NOT NULL AND :OLD.actor_id IS NULL))
        OR (:NEW.command_name<>:OLD.command_name OR (:NEW.command_name IS NULL AND :OLD.command_name IS NOT NULL)
            OR (:NEW.command_name IS NOT NULL AND :OLD.command_name IS NULL))
        OR (:NEW.command_origin<>:OLD.command_origin OR (:NEW.command_origin IS NULL AND :OLD.command_origin IS NOT NULL)
            OR (:NEW.command_origin IS NOT NULL AND :OLD.command_origin IS NULL))
        OR (DBMS_LOB.COMPARE(:NEW.authority_scope,:OLD.authority_scope)<>0 OR (:NEW.authority_scope IS NULL AND :OLD.authority_scope IS NOT NULL)
            OR (:NEW.authority_scope IS NOT NULL AND :OLD.authority_scope IS NULL))
        OR (:NEW.presenter_id<>:OLD.presenter_id OR (:NEW.presenter_id IS NULL AND :OLD.presenter_id IS NOT NULL)
            OR (:NEW.presenter_id IS NOT NULL AND :OLD.presenter_id IS NULL))
        OR (:NEW.approval_method<>:OLD.approval_method OR (:NEW.approval_method IS NULL AND :OLD.approval_method IS NOT NULL)
            OR (:NEW.approval_method IS NOT NULL AND :OLD.approval_method IS NULL))
        OR (:NEW.warning_id<>:OLD.warning_id OR (:NEW.warning_id IS NULL AND :OLD.warning_id IS NOT NULL)
            OR (:NEW.warning_id IS NOT NULL AND :OLD.warning_id IS NULL))
        OR (:NEW.presenter_nonce<>:OLD.presenter_nonce OR (:NEW.presenter_nonce IS NULL AND :OLD.presenter_nonce IS NOT NULL)
            OR (:NEW.presenter_nonce IS NOT NULL AND :OLD.presenter_nonce IS NULL))
        OR (:NEW.presenter_session_id<>:OLD.presenter_session_id OR (:NEW.presenter_session_id IS NULL AND :OLD.presenter_session_id IS NOT NULL)
            OR (:NEW.presenter_session_id IS NOT NULL AND :OLD.presenter_session_id IS NULL))
        OR (:NEW.host_generation_id<>:OLD.host_generation_id OR (:NEW.host_generation_id IS NULL AND :OLD.host_generation_id IS NOT NULL)
            OR (:NEW.host_generation_id IS NOT NULL AND :OLD.host_generation_id IS NULL))
        OR (DBMS_LOB.COMPARE(:NEW.agent_provider_id,:OLD.agent_provider_id)<>0 OR (:NEW.agent_provider_id IS NULL AND :OLD.agent_provider_id IS NOT NULL)
            OR (:NEW.agent_provider_id IS NOT NULL AND :OLD.agent_provider_id IS NULL))
        OR (DBMS_LOB.COMPARE(:NEW.agent_provider_plugin_id,:OLD.agent_provider_plugin_id)<>0 OR (:NEW.agent_provider_plugin_id IS NULL AND :OLD.agent_provider_plugin_id IS NOT NULL)
            OR (:NEW.agent_provider_plugin_id IS NOT NULL AND :OLD.agent_provider_plugin_id IS NULL))
        OR (:NEW.agent_runtime_artifact_revision<>:OLD.agent_runtime_artifact_revision OR (:NEW.agent_runtime_artifact_revision IS NULL AND :OLD.agent_runtime_artifact_revision IS NOT NULL)
            OR (:NEW.agent_runtime_artifact_revision IS NOT NULL AND :OLD.agent_runtime_artifact_revision IS NULL))
        OR (DBMS_LOB.COMPARE(:NEW.model_provider_id,:OLD.model_provider_id)<>0 OR (:NEW.model_provider_id IS NULL AND :OLD.model_provider_id IS NOT NULL)
            OR (:NEW.model_provider_id IS NOT NULL AND :OLD.model_provider_id IS NULL))
        OR (DBMS_LOB.COMPARE(:NEW.model_provider_plugin_id,:OLD.model_provider_plugin_id)<>0 OR (:NEW.model_provider_plugin_id IS NULL AND :OLD.model_provider_plugin_id IS NOT NULL)
            OR (:NEW.model_provider_plugin_id IS NOT NULL AND :OLD.model_provider_plugin_id IS NULL))
        OR (DBMS_LOB.COMPARE(:NEW.model_id,:OLD.model_id)<>0 OR (:NEW.model_id IS NULL AND :OLD.model_id IS NOT NULL)
            OR (:NEW.model_id IS NOT NULL AND :OLD.model_id IS NULL))
        OR (:NEW.model_provider_class<>:OLD.model_provider_class OR (:NEW.model_provider_class IS NULL AND :OLD.model_provider_class IS NOT NULL)
            OR (:NEW.model_provider_class IS NOT NULL AND :OLD.model_provider_class IS NULL))
        OR (:NEW.model_data_egress_class<>:OLD.model_data_egress_class OR (:NEW.model_data_egress_class IS NULL AND :OLD.model_data_egress_class IS NOT NULL)
            OR (:NEW.model_data_egress_class IS NOT NULL AND :OLD.model_data_egress_class IS NULL))
        OR (:NEW.memory_mode<>:OLD.memory_mode OR (:NEW.memory_mode IS NULL AND :OLD.memory_mode IS NOT NULL)
            OR (:NEW.memory_mode IS NOT NULL AND :OLD.memory_mode IS NULL))
        OR (DBMS_LOB.COMPARE(:NEW.memory_plugin_id,:OLD.memory_plugin_id)<>0 OR (:NEW.memory_plugin_id IS NULL AND :OLD.memory_plugin_id IS NOT NULL)
            OR (:NEW.memory_plugin_id IS NOT NULL AND :OLD.memory_plugin_id IS NULL))
        OR (DBMS_LOB.COMPARE(:NEW.memory_recall_provider_id,:OLD.memory_recall_provider_id)<>0 OR (:NEW.memory_recall_provider_id IS NULL AND :OLD.memory_recall_provider_id IS NOT NULL)
            OR (:NEW.memory_recall_provider_id IS NOT NULL AND :OLD.memory_recall_provider_id IS NULL))
        OR (DBMS_LOB.COMPARE(:NEW.memory_observe_provider_id,:OLD.memory_observe_provider_id)<>0 OR (:NEW.memory_observe_provider_id IS NULL AND :OLD.memory_observe_provider_id IS NOT NULL)
            OR (:NEW.memory_observe_provider_id IS NOT NULL AND :OLD.memory_observe_provider_id IS NULL))
        OR (DBMS_LOB.COMPARE(:NEW.memory_scope_id,:OLD.memory_scope_id)<>0 OR (:NEW.memory_scope_id IS NULL AND :OLD.memory_scope_id IS NOT NULL)
            OR (:NEW.memory_scope_id IS NOT NULL AND :OLD.memory_scope_id IS NULL))
        OR (:NEW.resource_reference<>:OLD.resource_reference OR (:NEW.resource_reference IS NULL AND :OLD.resource_reference IS NOT NULL)
            OR (:NEW.resource_reference IS NOT NULL AND :OLD.resource_reference IS NULL))
        OR (:NEW.resource_descriptor_digest<>:OLD.resource_descriptor_digest OR (:NEW.resource_descriptor_digest IS NULL AND :OLD.resource_descriptor_digest IS NOT NULL)
            OR (:NEW.resource_descriptor_digest IS NOT NULL AND :OLD.resource_descriptor_digest IS NULL))
        OR (:NEW.principal_class<>:OLD.principal_class OR (:NEW.principal_class IS NULL AND :OLD.principal_class IS NOT NULL)
            OR (:NEW.principal_class IS NOT NULL AND :OLD.principal_class IS NULL))
        OR (:NEW.agent_binding_digest<>:OLD.agent_binding_digest OR (:NEW.agent_binding_digest IS NULL AND :OLD.agent_binding_digest IS NOT NULL)
            OR (:NEW.agent_binding_digest IS NOT NULL AND :OLD.agent_binding_digest IS NULL))
        OR (:NEW.computer_binding_digest<>:OLD.computer_binding_digest OR (:NEW.computer_binding_digest IS NULL AND :OLD.computer_binding_digest IS NOT NULL)
            OR (:NEW.computer_binding_digest IS NOT NULL AND :OLD.computer_binding_digest IS NULL))
        OR (:NEW.physical_resource_lock_id<>:OLD.physical_resource_lock_id OR (:NEW.physical_resource_lock_id IS NULL AND :OLD.physical_resource_lock_id IS NOT NULL)
            OR (:NEW.physical_resource_lock_id IS NOT NULL AND :OLD.physical_resource_lock_id IS NULL))
        OR (:NEW.policy_digest<>:OLD.policy_digest OR (:NEW.policy_digest IS NULL AND :OLD.policy_digest IS NOT NULL)
            OR (:NEW.policy_digest IS NOT NULL AND :OLD.policy_digest IS NULL))
        OR (:NEW.limits_digest<>:OLD.limits_digest OR (:NEW.limits_digest IS NULL AND :OLD.limits_digest IS NOT NULL)
            OR (:NEW.limits_digest IS NOT NULL AND :OLD.limits_digest IS NULL))
        OR (:NEW.predicate_count<>:OLD.predicate_count OR (:NEW.predicate_count IS NULL AND :OLD.predicate_count IS NOT NULL)
            OR (:NEW.predicate_count IS NOT NULL AND :OLD.predicate_count IS NULL))
        OR (:NEW.computer_output_flow_id<>:OLD.computer_output_flow_id OR (:NEW.computer_output_flow_id IS NULL AND :OLD.computer_output_flow_id IS NOT NULL)
            OR (:NEW.computer_output_flow_id IS NOT NULL AND :OLD.computer_output_flow_id IS NULL))
        OR (:NEW.concurrency<>:OLD.concurrency OR (:NEW.concurrency IS NULL AND :OLD.concurrency IS NOT NULL)
            OR (:NEW.concurrency IS NOT NULL AND :OLD.concurrency IS NULL))
        OR (:NEW.plan_commitment<>:OLD.plan_commitment OR (:NEW.plan_commitment IS NULL AND :OLD.plan_commitment IS NOT NULL)
            OR (:NEW.plan_commitment IS NOT NULL AND :OLD.plan_commitment IS NULL))
        OR (:NEW.fingerprint<>:OLD.fingerprint OR (:NEW.fingerprint IS NULL AND :OLD.fingerprint IS NOT NULL)
            OR (:NEW.fingerprint IS NOT NULL AND :OLD.fingerprint IS NULL))
        OR (:NEW.request_schema_id<>:OLD.request_schema_id OR (:NEW.request_schema_id IS NULL AND :OLD.request_schema_id IS NOT NULL)
            OR (:NEW.request_schema_id IS NOT NULL AND :OLD.request_schema_id IS NULL))
        OR (:NEW.computer_allowance<>:OLD.computer_allowance OR (:NEW.computer_allowance IS NULL AND :OLD.computer_allowance IS NOT NULL)
            OR (:NEW.computer_allowance IS NOT NULL AND :OLD.computer_allowance IS NULL))
        OR (:NEW.delegation_lifetime_seconds<>:OLD.delegation_lifetime_seconds OR (:NEW.delegation_lifetime_seconds IS NULL AND :OLD.delegation_lifetime_seconds IS NOT NULL)
            OR (:NEW.delegation_lifetime_seconds IS NOT NULL AND :OLD.delegation_lifetime_seconds IS NULL))
        OR (:NEW.issued_at<>:OLD.issued_at OR (:NEW.issued_at IS NULL AND :OLD.issued_at IS NOT NULL)
            OR (:NEW.issued_at IS NOT NULL AND :OLD.issued_at IS NULL))
        OR (:NEW.expires_at<>:OLD.expires_at OR (:NEW.expires_at IS NULL AND :OLD.expires_at IS NOT NULL)
            OR (:NEW.expires_at IS NOT NULL AND :OLD.expires_at IS NULL))
        OR (DBMS_LOB.COMPARE(:NEW.response_construction_json,:OLD.response_construction_json)<>0 OR (:NEW.response_construction_json IS NULL AND :OLD.response_construction_json IS NOT NULL)
            OR (:NEW.response_construction_json IS NOT NULL AND :OLD.response_construction_json IS NULL))
        OR (:NEW.response_construction_display_digest<>:OLD.response_construction_display_digest OR (:NEW.response_construction_display_digest IS NULL AND :OLD.response_construction_display_digest IS NOT NULL)
            OR (:NEW.response_construction_display_digest IS NOT NULL AND :OLD.response_construction_display_digest IS NULL))
        OR (DBMS_LOB.COMPARE(:NEW.remote_channel_json,:OLD.remote_channel_json)<>0 OR (:NEW.remote_channel_json IS NULL AND :OLD.remote_channel_json IS NOT NULL)
            OR (:NEW.remote_channel_json IS NOT NULL AND :OLD.remote_channel_json IS NULL))
        OR :OLD.state IN ('consumed','expired','invalidated') OR :NEW.state_changed_at<:OLD.state_changed_at
        OR (:OLD.state='prepared' AND :NEW.state NOT IN ('approved','expired','invalidated'))
        OR (:OLD.state='approved' AND :NEW.state NOT IN ('consumed','expired','invalidated')) THEN
        RAISE_APPLICATION_ERROR(-20020,'Run challenge transition is incoherent');
    END IF;
    IF :NEW.state='consumed' THEN
        SELECT COUNT(*) INTO present FROM agent_run_sequential_delegations d
        JOIN jobs j ON j.id=d.job_id JOIN runs r ON r.id=d.run_id
        WHERE d.delegation_id=:NEW.delegation_id AND d.challenge_id=:NEW.challenge_id AND d.invocation_id=:NEW.invocation_id
            AND d.job_id=:NEW.job_id AND d.run_id=:NEW.run_id AND j.state='running' AND r.state='running'
            AND JSON_VALUE(d.delegation_scope_json,'$.actor_id.stringOnly()')=:NEW.actor_id
            AND ((JSON_QUERY(d.delegation_scope_json,'$.remote_channel' RETURNING CLOB) IS NULL
                    AND :NEW.remote_channel_json IS NULL)
                OR JSON_EQUAL(JSON_QUERY(d.delegation_scope_json,'$.remote_channel' RETURNING CLOB),:NEW.remote_channel_json))
            AND JSON_VALUE(d.delegation_scope_json,'$.command_origin.stringOnly()')=:NEW.command_origin
            AND DBMS_LOB.COMPARE(JSON_VALUE(d.delegation_scope_json,'$.authority_scope.stringOnly()' RETURNING CLOB),
                :NEW.authority_scope)=0
            AND JSON_VALUE(d.delegation_scope_json,'$.agent_binding_digest.stringOnly()')=:NEW.agent_binding_digest
            AND JSON_VALUE(d.delegation_scope_json,'$.computer_binding_digest.stringOnly()')=:NEW.computer_binding_digest
            AND JSON_VALUE(d.delegation_scope_json,'$.physical_resource_lock_id.stringOnly()')=:NEW.physical_resource_lock_id
            AND JSON_VALUE(d.delegation_scope_json,'$.policy_digest.stringOnly()')=:NEW.policy_digest
            AND JSON_VALUE(d.delegation_scope_json,'$.limits_digest.stringOnly()')=:NEW.limits_digest
            AND JSON_VALUE(d.delegation_scope_json,'$.predicate_count.numberOnly()' RETURNING NUMBER)=:NEW.predicate_count
            AND JSON_VALUE(d.delegation_scope_json,'$.plan_commitment.stringOnly()')=:NEW.plan_commitment
            AND JSON_VALUE(d.delegation_scope_json,'$.allowance_total.numberOnly()' RETURNING NUMBER)=:NEW.computer_allowance
            AND JSON_VALUE(d.delegation_scope_json,'$.issued_at.stringOnly()')=:NEW.issued_at
            AND JSON_VALUE(d.delegation_scope_json,'$.approved_at.stringOnly()')=:NEW.approved_at
            AND JSON_VALUE(d.delegation_scope_json,'$.consumed_at.stringOnly()')=:NEW.consumed_at
            AND TO_TIMESTAMP(JSON_VALUE(d.delegation_scope_json,'$.expires_at.stringOnly()'),'YYYY-MM-DD"T"HH24:MI:SS"Z"')
                = TO_TIMESTAMP(:NEW.consumed_at,'YYYY-MM-DD"T"HH24:MI:SS"Z"')
                    + NUMTODSINTERVAL(:NEW.delegation_lifetime_seconds,'SECOND');
        IF present<>1 THEN RAISE_APPLICATION_ERROR(-20020,'Consumed challenge lacks its exact lifecycle'); END IF;
    END IF;
END;
/
-- Shared challenge admission: exact tuples across both profiles and at most 256 active rows.
-- Compound triggers keep aggregate reads outside Oracle's mutating-row phase.
CREATE TRIGGER direct_challenge_admission
FOR INSERT OR UPDATE ON computer_supervised_challenges
COMPOUND TRIGGER
    TYPE captured_row IS RECORD (challenge_id VARCHAR2(36), authority_scope CLOB, resource_id VARCHAR2(71));
    TYPE captured_rows IS TABLE OF captured_row INDEX BY PLS_INTEGER;
    captured captured_rows; captured_count PLS_INTEGER:=0;
    PROCEDURE require_limit IS
        active_count NUMBER;
    BEGIN
        SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
            +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved'))
            INTO active_count FROM dual;
        IF active_count>256 THEN RAISE_APPLICATION_ERROR(-20021,'Shared challenge active limit reached'); END IF;
    END;
    BEFORE STATEMENT IS
        active_count NUMBER;
    BEGIN
        IF INSERTING OR UPDATING('AUTHORITY_SCOPE') OR UPDATING('PHYSICAL_RESOURCE_LOCK_ID') OR UPDATING('STATE') THEN
            UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
            IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20021,'Challenge writer gate is unavailable'); END IF;
            IF INSERTING THEN
                SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
                    +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved'))
                    INTO active_count FROM dual;
                IF active_count>=256 THEN RAISE_APPLICATION_ERROR(-20021,'Shared challenge active limit reached'); END IF;
            END IF;
        END IF;
    END BEFORE STATEMENT;
    AFTER EACH ROW IS
    BEGIN
        IF INSERTING OR UPDATING('AUTHORITY_SCOPE') OR UPDATING('PHYSICAL_RESOURCE_LOCK_ID') OR UPDATING('STATE') THEN
            IF INSERTING OR :NEW.state IN ('prepared','approved') THEN
                captured_count:=captured_count+1;
                captured(captured_count).challenge_id:=:NEW.challenge_id;
                captured(captured_count).authority_scope:=:NEW.authority_scope;
                captured(captured_count).resource_id:=:NEW.physical_resource_lock_id;
            END IF;
        END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS
        matches NUMBER; scope_value CLOB; resource_value VARCHAR2(71); identity_value VARCHAR2(36);
    BEGIN
        IF INSERTING OR UPDATING('AUTHORITY_SCOPE') OR UPDATING('PHYSICAL_RESOURCE_LOCK_ID') OR UPDATING('STATE') THEN
            require_limit;
            FOR i IN 1..captured_count LOOP
                scope_value:=captured(i).authority_scope;
                resource_value:=captured(i).resource_id;
                identity_value:=captured(i).challenge_id;
                SELECT (SELECT COUNT(*) FROM computer_supervised_challenges
                        WHERE physical_resource_lock_id=resource_value AND challenge_id<>identity_value
                            AND state IN ('prepared','approved') AND DBMS_LOB.COMPARE(authority_scope,scope_value)=0)
                    +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
                        WHERE physical_resource_lock_id=resource_value AND state IN ('prepared','approved')
                            AND DBMS_LOB.COMPARE(authority_scope,scope_value)=0)
                    INTO matches FROM dual;
                IF matches<>0 THEN RAISE_APPLICATION_ERROR(-20021,'Shared challenge tuple is already active'); END IF;
            END LOOP;
        END IF;
    END AFTER STATEMENT;
END;
/
CREATE TRIGGER sequential_challenge_admission
FOR INSERT OR UPDATE ON agent_run_sequential_supervised_challenges
COMPOUND TRIGGER
    TYPE captured_row IS RECORD (challenge_id VARCHAR2(36), authority_scope CLOB, resource_id VARCHAR2(71));
    TYPE captured_rows IS TABLE OF captured_row INDEX BY PLS_INTEGER;
    captured captured_rows; captured_count PLS_INTEGER:=0;
    PROCEDURE require_limit IS
        active_count NUMBER;
    BEGIN
        SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
            +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved'))
            INTO active_count FROM dual;
        IF active_count>256 THEN RAISE_APPLICATION_ERROR(-20021,'Shared challenge active limit reached'); END IF;
    END;
    BEFORE STATEMENT IS
        active_count NUMBER;
    BEGIN
        IF INSERTING OR UPDATING('AUTHORITY_SCOPE') OR UPDATING('PHYSICAL_RESOURCE_LOCK_ID') OR UPDATING('STATE') THEN
            UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
            IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20021,'Challenge writer gate is unavailable'); END IF;
            IF INSERTING THEN
                SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
                    +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved'))
                    INTO active_count FROM dual;
                IF active_count>=256 THEN RAISE_APPLICATION_ERROR(-20021,'Shared challenge active limit reached'); END IF;
            END IF;
        END IF;
    END BEFORE STATEMENT;
    AFTER EACH ROW IS
    BEGIN
        IF INSERTING OR UPDATING('AUTHORITY_SCOPE') OR UPDATING('PHYSICAL_RESOURCE_LOCK_ID') OR UPDATING('STATE') THEN
            IF INSERTING OR :NEW.state IN ('prepared','approved') THEN
                captured_count:=captured_count+1;
                captured(captured_count).challenge_id:=:NEW.challenge_id;
                captured(captured_count).authority_scope:=:NEW.authority_scope;
                captured(captured_count).resource_id:=:NEW.physical_resource_lock_id;
            END IF;
        END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS
        matches NUMBER; scope_value CLOB; resource_value VARCHAR2(71); identity_value VARCHAR2(36);
    BEGIN
        IF INSERTING OR UPDATING('AUTHORITY_SCOPE') OR UPDATING('PHYSICAL_RESOURCE_LOCK_ID') OR UPDATING('STATE') THEN
            require_limit;
            FOR i IN 1..captured_count LOOP
                scope_value:=captured(i).authority_scope;
                resource_value:=captured(i).resource_id;
                identity_value:=captured(i).challenge_id;
                SELECT (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
                        WHERE physical_resource_lock_id=resource_value AND challenge_id<>identity_value
                            AND state IN ('prepared','approved') AND DBMS_LOB.COMPARE(authority_scope,scope_value)=0)
                    +(SELECT COUNT(*) FROM computer_supervised_challenges
                        WHERE physical_resource_lock_id=resource_value AND state IN ('prepared','approved')
                            AND DBMS_LOB.COMPARE(authority_scope,scope_value)=0)
                    INTO matches FROM dual;
                IF matches<>0 THEN RAISE_APPLICATION_ERROR(-20021,'Shared challenge tuple is already active'); END IF;
            END LOOP;
        END IF;
    END AFTER STATEMENT;
END;
/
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
