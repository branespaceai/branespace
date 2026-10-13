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
