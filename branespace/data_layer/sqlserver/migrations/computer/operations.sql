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
