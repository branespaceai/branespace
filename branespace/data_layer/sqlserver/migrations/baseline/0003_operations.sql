CREATE TABLE operational_failures (
    failure_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    problem_key nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    active TINYINT NOT NULL CHECK (active IN (0,1)),
    revision BIGINT NOT NULL CHECK (revision>0),
    event_sequence BIGINT NOT NULL,
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    FOREIGN KEY (failure_id) REFERENCES branes(id),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
)
/
CREATE UNIQUE INDEX operational_active_key ON operational_failures(problem_key) WHERE active=1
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
    receipt_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    event_sequence BIGINT NOT NULL,
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
)
/
CREATE TABLE operational_failure_requests (
    request_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    failure_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    event_sequence BIGINT NOT NULL,
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    FOREIGN KEY (failure_id) REFERENCES branes(id),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
)
/
CREATE TABLE operational_failure_projection (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    event_sequence BIGINT DEFAULT 0 NOT NULL CHECK (event_sequence>=0),
    episode_count BIGINT DEFAULT 0 NOT NULL CHECK (episode_count>=0),
    active_count BIGINT DEFAULT 0 NOT NULL CHECK (active_count>=0),
    observation_count BIGINT DEFAULT 0 NOT NULL CHECK (observation_count>=0),
    request_count BIGINT DEFAULT 0 NOT NULL CHECK (request_count>=0)
)
/
INSERT INTO operational_failure_projection(singleton) VALUES (1)
/
CREATE INDEX operational_event_watermark ON events (source,
    sequence)
/
CREATE TABLE notifications (
    notification_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    source_kind nvarchar(6) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (source_kind IN ('kernel','plugin')),
    source_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_key nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_scope nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    release_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    title nvarchar(160) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    body nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    severity nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (severity IN ('info','success','warning','error')),
    evidence_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(evidence_json,VALUE)=1),
    published_event_sequence BIGINT NOT NULL,
    FOREIGN KEY (notification_id) REFERENCES branes(id),
    FOREIGN KEY (published_event_sequence) REFERENCES events(sequence),
    CHECK (DATALENGTH(notification_id)<=512)
)
/
CREATE UNIQUE INDEX notifications_u1 ON notifications(published_event_sequence)
/
CREATE UNIQUE INDEX notifications_u2 ON notifications(source_kind,source_id,source_key)
/
CREATE TABLE notification_attention (
    notification_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    recipient_scope nvarchar(14) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (recipient_scope='local.operator'),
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
    FOREIGN KEY (last_event_sequence) REFERENCES events(sequence),
    CHECK (DATALENGTH(notification_id)<=512)
)
/
CREATE INDEX notification_inbox_idx ON notification_attention(notification_id) WHERE dismissed_event_sequence IS NULL
/
CREATE INDEX notification_unread_idx ON notification_attention(notification_id) WHERE read_event_sequence IS NULL AND dismissed_event_sequence IS NULL
/
CREATE INDEX notification_last_event_idx ON notification_attention (last_event_sequence)
/
CREATE TABLE notification_projection (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    event_sequence BIGINT DEFAULT 0 NOT NULL CHECK (event_sequence>=0),
    notice_count BIGINT DEFAULT 0 NOT NULL CHECK (notice_count>=0),
    inbox_count BIGINT DEFAULT 0 NOT NULL CHECK (inbox_count>=0),
    unread_count BIGINT DEFAULT 0 NOT NULL CHECK (unread_count>=0)
)
/
INSERT INTO notification_projection(singleton) VALUES (1)
/
CREATE TABLE external_authorization_registration_slots (
    slot_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    revision BIGINT NOT NULL CHECK (revision>=1),
    registration_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    record_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    last_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK ((registration_id IS NULL AND record_digest IS NULL)
        OR (registration_id IS NOT NULL AND record_digest IS NOT NULL)),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(last_event_id)<=72)
)
/
CREATE TABLE agent_tool_operation_approvals (
    approval_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    run_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_model_move_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(11) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('prepared','approved','consumed','denied','expired','invalidated')),
    revision TINYINT NOT NULL CHECK (revision BETWEEN 1 AND 3),
    record_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    record_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(record_json,VALUE)=1),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (approval_id) REFERENCES branes(id),
    FOREIGN KEY (run_id) REFERENCES runs(id),
    FOREIGN KEY (source_model_move_id) REFERENCES moves(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(approval_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX agent_tool_operation_approvals_u1 ON agent_tool_operation_approvals(source_event_id)
/
CREATE UNIQUE INDEX tool_one_pending_approval ON agent_tool_operation_approvals(run_id) WHERE state IN ('prepared','approved')
/
CREATE TABLE agent_tool_remote_sources (
    source_brane_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    revision BIGINT NOT NULL CHECK (revision>0),
    state nvarchar(8) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('active','disabled','deleted')),
    content_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(content_json,VALUE)=1),
    content_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    connection_id nvarchar(37) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    connection_created_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (source_brane_id) REFERENCES branes(id),
    FOREIGN KEY (connection_id) REFERENCES connections(connection_id),
    FOREIGN KEY (connection_created_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(source_brane_id)<=72),
    CHECK (DATALENGTH(connection_created_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX agent_tool_remote_sources_u1 ON agent_tool_remote_sources(source_event_id)
/
CREATE TABLE computer_supervised_challenges (
    schema_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    challenge_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    profile_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('prepared','approved','consumed','expired','invalidated')),
    actor_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    command_name nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    command_origin nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_scope nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    presenter_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    approval_method nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    host_generation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    resource_reference nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    physical_resource_lock_id nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(physical_resource_lock_id, '^sha256:[0-9a-f]{64}$', 'c')),
    binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    policy_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    limits_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    plan_commitment nvarchar(76) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    fingerprint nvarchar(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    request_schema_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    warning_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    issued_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    expires_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state_changed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    approved_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    consumed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    authority_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    invalidation_code nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8
)
/
CREATE TABLE computer_supervised_authorities (
    schema_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    authority_form nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    actor_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    command_origin nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_scope nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    presenter_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    approval_method nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    challenge_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    host_generation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    policy_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    limits_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    plan_commitment nvarchar(76) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    approved_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    consumed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    expires_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
)
/
CREATE TABLE computer_execution_operations (
    schema_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    profile_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('intent_recorded','terminal_recorded')),
    actor_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    command_name nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    command_origin nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_scope nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    challenge_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    policy_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    limits_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    plan_commitment nvarchar(76) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    physical_resource_lock_id nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(physical_resource_lock_id, '^sha256:[0-9a-f]{64}$', 'c')),
    request_schema_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    warning_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    http_idempotency_request_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    intent_event_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    terminal_event_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    provider_outcome nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8,
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
)
/
CREATE TABLE agent_run_sequential_computer_operations (
    schema_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    schema_version BIGINT NOT NULL CHECK (schema_version = 1),
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    invocation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    run_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    move_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    move_sequence BIGINT NOT NULL CHECK (move_sequence > 0),
    delegation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    delegation_scope_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    allowance_ordinal BIGINT NOT NULL CHECK (allowance_ordinal > 0),
    physical_resource_lock_id nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(physical_resource_lock_id, '^sha256:[0-9a-f]{64}$', 'c')),
    binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    policy_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    limits_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    plan_commitment nvarchar(76) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_request_commitment nvarchar(76) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('intent_recorded','terminal_recorded')),
    intent_event_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    terminal_event_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    provider_outcome nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8,
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
)
/
CREATE TABLE computer_execution_physical_resource_reservations (
    physical_resource_lock_id nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    operation_schema_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    reserved_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
)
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
CREATE TABLE agent_run_sequential_delegations (
    schema_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (schema_id='computer.execute.run_delegation.v1'),
    schema_version TINYINT NOT NULL CHECK (schema_version=1),
    delegation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    challenge_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    invocation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    run_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    delegation_scope_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(delegation_scope_json,VALUE)=1),
    delegation_scope_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(11) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('active','exhausted','expired','revoked','closed','quarantined')),
    revision BIGINT NOT NULL CHECK (revision>0),
    allowance_reserved BIGINT NOT NULL CHECK (allowance_reserved>=0),
    next_allowance_ordinal BIGINT NOT NULL,
    active_operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    state_changed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    terminal_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    terminal_reason nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8
        CHECK (terminal_reason IN ('run_completed','run_failed','run_cancelled','computer_outcome_unknown')),
    CHECK (next_allowance_ordinal=allowance_reserved+1),
    FOREIGN KEY (job_id) REFERENCES jobs(id),
    FOREIGN KEY (run_id) REFERENCES runs(id)
)
/
CREATE UNIQUE INDEX agent_run_sequential_delegations_u1 ON agent_run_sequential_delegations(challenge_id)
/
CREATE UNIQUE INDEX agent_run_sequential_delegations_u2 ON agent_run_sequential_delegations(invocation_id)
/
CREATE UNIQUE INDEX agent_run_sequential_delegations_u3 ON agent_run_sequential_delegations(job_id)
/
CREATE UNIQUE INDEX agent_run_sequential_delegations_u4 ON agent_run_sequential_delegations(run_id)
/
CREATE INDEX sequential_delegations_state ON agent_run_sequential_delegations (state,
    state_changed_at,
    delegation_id)
/
CREATE TABLE agent_run_sequential_move_prefixes (
    delegation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    run_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    move_count BIGINT DEFAULT 0 NOT NULL CHECK (move_count>=0),
    last_move_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    last_move_state nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (last_move_state IN ('pending','running','completed','failed','skipped')),
    CHECK ((move_count=0 AND last_move_id IS NULL AND last_move_state IS NULL)
        OR (move_count>0 AND last_move_id IS NOT NULL AND last_move_state IS NOT NULL)),
    FOREIGN KEY (delegation_id) REFERENCES agent_run_sequential_delegations(delegation_id),
    FOREIGN KEY (run_id) REFERENCES runs(id),
    FOREIGN KEY (last_move_id) REFERENCES moves(id)
)
/
CREATE UNIQUE INDEX agent_run_sequential_move_prefixes_u1 ON agent_run_sequential_move_prefixes(delegation_id)
/
CREATE UNIQUE INDEX agent_run_sequential_move_prefixes_u2 ON agent_run_sequential_move_prefixes(last_move_id) WHERE last_move_id IS NOT NULL
/
CREATE TABLE agent_run_sequential_supervised_challenges (
    schema_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    schema_version BIGINT NOT NULL,
    challenge_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    invocation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    execution_profile nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    actor_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    command_name nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    command_origin nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_scope nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    presenter_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    approval_method nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    warning_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    presenter_nonce nvarchar(43) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    presenter_session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    host_generation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    agent_provider_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    agent_provider_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    agent_runtime_artifact_revision nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    model_provider_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    model_provider_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    model_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    model_provider_class nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    model_data_egress_class nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    memory_mode nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    memory_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    memory_recall_provider_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    memory_observe_provider_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    memory_scope_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    resource_reference nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    resource_descriptor_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    principal_class nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    agent_binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    computer_binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    physical_resource_lock_id nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    policy_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    limits_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    predicate_count BIGINT NOT NULL,
    computer_output_flow_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    concurrency BIGINT NOT NULL,
    plan_commitment nvarchar(76) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    fingerprint nvarchar(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    request_schema_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    computer_allowance BIGINT NOT NULL,
    delegation_lifetime_seconds BIGINT NOT NULL,
    issued_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    expires_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state_changed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    approved_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    consumed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    run_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    delegation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    invalidation_code nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8,
    response_construction_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    response_construction_display_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    remote_channel_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8
)
/
CREATE UNIQUE INDEX agent_run_sequential_supervised_challenges_u1 ON agent_run_sequential_supervised_challenges(invocation_id)
/
CREATE UNIQUE INDEX agent_run_sequential_supervised_challenges_u2 ON agent_run_sequential_supervised_challenges(presenter_nonce)
/
CREATE UNIQUE INDEX agent_run_sequential_supervised_challenges_u3 ON agent_run_sequential_supervised_challenges(plan_commitment)
/
CREATE UNIQUE INDEX agent_run_sequential_supervised_challenges_u4 ON agent_run_sequential_supervised_challenges(job_id) WHERE job_id IS NOT NULL
/
CREATE UNIQUE INDEX agent_run_sequential_supervised_challenges_u5 ON agent_run_sequential_supervised_challenges(run_id) WHERE run_id IS NOT NULL
/
CREATE UNIQUE INDEX agent_run_sequential_supervised_challenges_u6 ON agent_run_sequential_supervised_challenges(delegation_id) WHERE delegation_id IS NOT NULL
/
CREATE INDEX sequential_challenge_expiry ON agent_run_sequential_supervised_challenges (state,
    expires_at,
    challenge_id)
/
CREATE INDEX direct_challenge_expiry ON computer_supervised_challenges (state,
    expires_at,
    challenge_id)
/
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
