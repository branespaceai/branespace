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
