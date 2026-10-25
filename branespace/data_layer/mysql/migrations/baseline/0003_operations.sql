-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE operational_failures (
    failure_id VARCHAR(512) PRIMARY KEY,
    problem_key VARCHAR(512) NOT NULL,
    active TINYINT NOT NULL CHECK (active IN (0,1)),
    revision BIGINT NOT NULL CHECK (revision>0),
    event_sequence BIGINT NOT NULL,
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    FOREIGN KEY (failure_id) REFERENCES branes(id),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX operational_active_key ON operational_failures ((CASE WHEN active=1 THEN problem_key END))
/
CREATE INDEX operational_active_page ON operational_failures (active,
    failure_id)
/
CREATE INDEX operational_problem_history ON operational_failures (problem_key,
    event_sequence DESC)
/
CREATE INDEX operational_latest_event ON operational_failures (event_sequence)
/
CREATE TABLE operational_failure_observations (
    receipt_id VARCHAR(512) PRIMARY KEY,
    event_sequence BIGINT NOT NULL,
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE operational_failure_requests (
    request_id VARCHAR(512) PRIMARY KEY,
    failure_id VARCHAR(512) NOT NULL,
    event_sequence BIGINT NOT NULL,
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    FOREIGN KEY (failure_id) REFERENCES branes(id),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE operational_failure_projection (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    event_sequence BIGINT DEFAULT 0 NOT NULL CHECK (event_sequence>=0),
    episode_count BIGINT DEFAULT 0 NOT NULL CHECK (episode_count>=0),
    active_count BIGINT DEFAULT 0 NOT NULL CHECK (active_count>=0),
    observation_count BIGINT DEFAULT 0 NOT NULL CHECK (observation_count>=0),
    request_count BIGINT DEFAULT 0 NOT NULL CHECK (request_count>=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO operational_failure_projection(singleton) VALUES (1)
/
CREATE INDEX operational_event_watermark ON events (source,
    sequence)
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE notifications (
    notification_id VARCHAR(256) PRIMARY KEY,
    source_kind VARCHAR(6) NOT NULL CHECK (source_kind IN ('kernel','plugin')),
    source_id VARCHAR(256) NOT NULL,
    source_key VARCHAR(128) NOT NULL,
    source_scope LONGTEXT NOT NULL,
    release_id LONGTEXT NOT NULL,
    title VARCHAR(160) NOT NULL,
    body LONGTEXT NOT NULL,
    severity VARCHAR(7) NOT NULL CHECK (severity IN ('info','success','warning','error')),
    evidence_json LONGTEXT NOT NULL CHECK (JSON_VALID(evidence_json)=1),
    published_event_sequence BIGINT NOT NULL UNIQUE,
    UNIQUE (source_kind,source_id,source_key),
    FOREIGN KEY (notification_id) REFERENCES branes(id),
    FOREIGN KEY (published_event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE notification_attention (
    notification_id VARCHAR(256) PRIMARY KEY,
    recipient_scope VARCHAR(14) NOT NULL CHECK (recipient_scope='local.operator'),
    read_event_sequence BIGINT,
    dismissed_event_sequence BIGINT,
    revision TINYINT NOT NULL CHECK (revision BETWEEN 1 AND 3),
    last_event_sequence BIGINT NOT NULL,
    CHECK (dismissed_event_sequence IS NULL OR read_event_sequence IS NOT NULL),
    CHECK (read_event_sequence IS NULL OR read_event_sequence<=last_event_sequence),
    CHECK (dismissed_event_sequence IS NULL OR dismissed_event_sequence=last_event_sequence),
    FOREIGN KEY (notification_id) REFERENCES notifications(notification_id),
    FOREIGN KEY (read_event_sequence) REFERENCES events(sequence),
    FOREIGN KEY (dismissed_event_sequence) REFERENCES events(sequence),
    FOREIGN KEY (last_event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX notification_inbox_idx ON notification_attention ((CASE WHEN dismissed_event_sequence IS NULL THEN notification_id END))
/
CREATE INDEX notification_unread_idx ON notification_attention ((CASE WHEN read_event_sequence IS NULL AND dismissed_event_sequence IS NULL THEN notification_id END))
/
CREATE INDEX notification_last_event_idx ON notification_attention (last_event_sequence)
/
CREATE TABLE notification_projection (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    event_sequence BIGINT DEFAULT 0 NOT NULL CHECK (event_sequence>=0),
    notice_count BIGINT DEFAULT 0 NOT NULL CHECK (notice_count>=0),
    inbox_count BIGINT DEFAULT 0 NOT NULL CHECK (inbox_count>=0),
    unread_count BIGINT DEFAULT 0 NOT NULL CHECK (unread_count>=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO notification_projection(singleton) VALUES (1)
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE external_authorization_registration_slots (
    slot_digest VARCHAR(71) PRIMARY KEY,
    revision BIGINT NOT NULL CHECK (revision>=1),
    registration_id VARCHAR(36),
    record_digest VARCHAR(71),
    last_event_id VARCHAR(36) NOT NULL,
    CHECK ((registration_id IS NULL AND record_digest IS NULL)
        OR (registration_id IS NOT NULL AND record_digest IS NOT NULL)),
    FOREIGN KEY (last_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX authorization_registration_identity ON events ((CAST((CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration.published'
        THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.registration_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.registration_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.registration_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.registration_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))))
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE agent_tool_operation_approvals (
    approval_id VARCHAR(36) PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL,
    source_model_move_id VARCHAR(36) NOT NULL,
    state VARCHAR(11) NOT NULL CHECK (state IN ('prepared','approved','consumed','denied','expired','invalidated')),
    revision TINYINT NOT NULL CHECK (revision BETWEEN 1 AND 3),
    record_digest VARCHAR(71) NOT NULL,
    record_json LONGTEXT NOT NULL CHECK (JSON_VALID(record_json)=1),
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    FOREIGN KEY (approval_id) REFERENCES branes(id),
    FOREIGN KEY (run_id) REFERENCES runs(id),
    FOREIGN KEY (source_model_move_id) REFERENCES moves(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX tool_one_pending_approval ON agent_tool_operation_approvals ((CASE WHEN state IN ('prepared','approved') THEN run_id END))
/
CREATE TRIGGER tool_approval_projection_ins BEFORE INSERT ON agent_tool_operation_approvals FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SELECT COUNT(*) INTO valid FROM dual
    WHERE ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_version')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_version')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_version')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.record_json, '$.schema_version')=1 AND (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin IN ('agent.run.tool_operation_approval.v1','agent.run.tool_delegated_operation_approval.v1','agent.run.tool_remembered_operation_approval.v1','agent.run.remote_tool_operation_approval.v1','agent.run.typed_tool_remembered_operation_approval.v1') AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.approval_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.approval_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.approval_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.approval_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.run_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.run_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.run_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.run_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.source_model_move_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.source_model_move_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.source_model_move_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.source_model_move_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.state')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.state')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.state')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.state AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.revision')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.revision')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.revision')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.revision);
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20015,MESSAGE_TEXT='Tool approval projection is inconsistent'; END IF;
END
/
CREATE TRIGGER tool_approval_projection_upd BEFORE UPDATE ON agent_tool_operation_approvals FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SELECT COUNT(*) INTO valid FROM dual
    WHERE ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_version')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_version')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_version')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.record_json, '$.schema_version')=1 AND (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin IN ('agent.run.tool_operation_approval.v1','agent.run.tool_delegated_operation_approval.v1','agent.run.tool_remembered_operation_approval.v1','agent.run.remote_tool_operation_approval.v1','agent.run.typed_tool_remembered_operation_approval.v1') AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.approval_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.approval_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.approval_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.approval_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.run_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.run_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.run_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.run_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.source_model_move_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.source_model_move_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.source_model_move_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.source_model_move_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.state')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.state')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.state')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.state AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.revision')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.revision')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.revision')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.revision);
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20015,MESSAGE_TEXT='Tool approval projection is inconsistent'; END IF;
END
/
CREATE TABLE agent_tool_remote_sources (
    source_brane_id VARCHAR(36) PRIMARY KEY,
    revision BIGINT NOT NULL CHECK (revision>0),
    state VARCHAR(8) NOT NULL CHECK (state IN ('active','disabled','deleted')),
    content_json LONGTEXT NOT NULL CHECK (JSON_VALID(content_json)=1),
    content_digest VARCHAR(71) NOT NULL,
    connection_id VARCHAR(37) NOT NULL,
    connection_created_event_id VARCHAR(36) NOT NULL,
    source_binding_digest VARCHAR(71) NOT NULL,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    FOREIGN KEY (source_brane_id) REFERENCES branes(id),
    FOREIGN KEY (connection_id) REFERENCES connections(connection_id),
    FOREIGN KEY (connection_created_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX tool_invocation_reservation ON events ((CAST((CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.run_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.run_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.run_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.run_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))),
    (CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN (JSON_VALUE(payload_json, '$.call_ordinal' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)) END))
/
CREATE UNIQUE INDEX tool_invocation_identity ON events ((CAST((CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))))
/
CREATE UNIQUE INDEX tool_approval_consumption ON events ((CAST((CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.approved_record.approval_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.record.approved_record.approval_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.approved_record.approval_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.record.approved_record.approval_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))))
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE computer_supervised_challenges (
    schema_id VARCHAR(256) NOT NULL,
    challenge_id VARCHAR(36) NOT NULL PRIMARY KEY,
    profile_id VARCHAR(256) NOT NULL,
    state VARCHAR(256) NOT NULL CHECK (state IN ('prepared','approved','consumed','expired','invalidated')),
    actor_id VARCHAR(256) NOT NULL,
    command_name VARCHAR(256) NOT NULL,
    command_origin VARCHAR(256) NOT NULL,
    authority_scope LONGTEXT NOT NULL,
    presenter_id VARCHAR(256) NOT NULL,
    approval_method VARCHAR(256) NOT NULL,
    host_generation_id VARCHAR(36) NOT NULL,
    resource_reference VARCHAR(36) NOT NULL,
    physical_resource_lock_id VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(physical_resource_lock_id, '^sha256:[0-9a-f]{64}$', 'c')),
    binding_digest VARCHAR(71) NOT NULL,
    policy_digest VARCHAR(71) NOT NULL,
    limits_digest VARCHAR(71) NOT NULL,
    plan_commitment VARCHAR(76) NOT NULL,
    fingerprint VARCHAR(16) NOT NULL,
    request_schema_id VARCHAR(256) NOT NULL,
    warning_id VARCHAR(256) NOT NULL,
    issued_at VARCHAR(24) NOT NULL,
    expires_at VARCHAR(24) NOT NULL,
    state_changed_at VARCHAR(24) NOT NULL,
    approved_at VARCHAR(24),
    consumed_at VARCHAR(24),
    authority_id VARCHAR(36),
    operation_id VARCHAR(36),
    invalidation_code VARCHAR(256)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE computer_supervised_authorities (
    schema_id VARCHAR(256) NOT NULL,
    authority_id VARCHAR(36) NOT NULL PRIMARY KEY,
    authority_form VARCHAR(256) NOT NULL,
    actor_id VARCHAR(256) NOT NULL,
    command_origin VARCHAR(256) NOT NULL,
    authority_scope LONGTEXT NOT NULL,
    presenter_id VARCHAR(256) NOT NULL,
    approval_method VARCHAR(256) NOT NULL,
    challenge_id VARCHAR(36) NOT NULL,
    operation_id VARCHAR(36) NOT NULL,
    host_generation_id VARCHAR(36) NOT NULL,
    binding_digest VARCHAR(71) NOT NULL,
    policy_digest VARCHAR(71) NOT NULL,
    limits_digest VARCHAR(71) NOT NULL,
    plan_commitment VARCHAR(76) NOT NULL,
    approved_at VARCHAR(24) NOT NULL,
    consumed_at VARCHAR(24) NOT NULL,
    expires_at VARCHAR(24) NOT NULL,
    authority_digest VARCHAR(71) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE computer_execution_operations (
    schema_id VARCHAR(256) NOT NULL,
    operation_id VARCHAR(36) NOT NULL PRIMARY KEY,
    profile_id VARCHAR(256) NOT NULL,
    state VARCHAR(256) NOT NULL CHECK (state IN ('intent_recorded','terminal_recorded')),
    actor_id VARCHAR(256) NOT NULL,
    command_name VARCHAR(256) NOT NULL,
    command_origin VARCHAR(256) NOT NULL,
    authority_scope LONGTEXT NOT NULL,
    challenge_id VARCHAR(36) NOT NULL,
    authority_id VARCHAR(36) NOT NULL,
    authority_digest VARCHAR(71) NOT NULL,
    binding_digest VARCHAR(71) NOT NULL,
    policy_digest VARCHAR(71) NOT NULL,
    limits_digest VARCHAR(71) NOT NULL,
    plan_commitment VARCHAR(76) NOT NULL,
    physical_resource_lock_id VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(physical_resource_lock_id, '^sha256:[0-9a-f]{64}$', 'c')),
    request_schema_id VARCHAR(256) NOT NULL,
    warning_id VARCHAR(256) NOT NULL,
    http_idempotency_request_digest VARCHAR(71),
    intent_event_id VARCHAR(36) NOT NULL,
    terminal_event_id VARCHAR(36),
    provider_outcome VARCHAR(256),
    created_at VARCHAR(24) NOT NULL,
    updated_at VARCHAR(24) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE agent_run_sequential_computer_operations (
    schema_id VARCHAR(256) NOT NULL,
    schema_version BIGINT NOT NULL CHECK (schema_version = 1),
    operation_id VARCHAR(36) NOT NULL PRIMARY KEY,
    invocation_id VARCHAR(36) NOT NULL,
    job_id VARCHAR(36) NOT NULL,
    run_id VARCHAR(36) NOT NULL,
    move_id VARCHAR(36) NOT NULL,
    move_sequence BIGINT NOT NULL CHECK (move_sequence > 0),
    delegation_id VARCHAR(36) NOT NULL,
    delegation_scope_digest VARCHAR(71) NOT NULL,
    allowance_ordinal BIGINT NOT NULL CHECK (allowance_ordinal > 0),
    physical_resource_lock_id VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(physical_resource_lock_id, '^sha256:[0-9a-f]{64}$', 'c')),
    binding_digest VARCHAR(71) NOT NULL,
    policy_digest VARCHAR(71) NOT NULL,
    limits_digest VARCHAR(71) NOT NULL,
    plan_commitment VARCHAR(76) NOT NULL,
    operation_request_commitment VARCHAR(76) NOT NULL,
    state VARCHAR(256) NOT NULL CHECK (state IN ('intent_recorded','terminal_recorded')),
    intent_event_id VARCHAR(36) NOT NULL,
    terminal_event_id VARCHAR(36),
    provider_outcome VARCHAR(256),
    created_at VARCHAR(24) NOT NULL,
    updated_at VARCHAR(24) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE computer_execution_physical_resource_reservations (
    physical_resource_lock_id VARCHAR(71) NOT NULL PRIMARY KEY,
    operation_schema_id VARCHAR(256) NOT NULL,
    operation_id VARCHAR(36) NOT NULL,
    reserved_at VARCHAR(24) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX computer_direct_state ON computer_execution_operations (state,
    created_at,
    operation_id)
/
CREATE INDEX computer_run_state ON agent_run_sequential_computer_operations (state,
    created_at,
    operation_id)
/
CREATE INDEX computer_direct_intent ON computer_execution_operations (intent_event_id)
/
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
