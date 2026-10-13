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
