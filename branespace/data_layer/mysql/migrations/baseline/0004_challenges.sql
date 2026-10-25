-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE agent_run_sequential_supervised_challenges (
    schema_id VARCHAR(256) NOT NULL,
    schema_version BIGINT NOT NULL,
    challenge_id VARCHAR(36) PRIMARY KEY,
    invocation_id VARCHAR(36) NOT NULL UNIQUE,
    execution_profile VARCHAR(256) NOT NULL,
    state VARCHAR(256) NOT NULL,
    actor_id VARCHAR(256) NOT NULL,
    command_name VARCHAR(256) NOT NULL,
    command_origin VARCHAR(256) NOT NULL,
    authority_scope LONGTEXT NOT NULL,
    presenter_id VARCHAR(256) NOT NULL,
    approval_method VARCHAR(256) NOT NULL,
    warning_id VARCHAR(256) NOT NULL,
    presenter_nonce VARCHAR(43) NOT NULL UNIQUE,
    presenter_session_id VARCHAR(36),
    host_generation_id VARCHAR(36) NOT NULL,
    agent_provider_id LONGTEXT NOT NULL,
    agent_provider_plugin_id LONGTEXT NOT NULL,
    agent_runtime_artifact_revision VARCHAR(71) NOT NULL,
    model_provider_id LONGTEXT NOT NULL,
    model_provider_plugin_id LONGTEXT NOT NULL,
    model_id LONGTEXT NOT NULL,
    model_provider_class VARCHAR(256) NOT NULL,
    model_data_egress_class VARCHAR(256) NOT NULL,
    memory_mode VARCHAR(256) NOT NULL,
    memory_plugin_id LONGTEXT,
    memory_recall_provider_id LONGTEXT,
    memory_observe_provider_id LONGTEXT,
    memory_scope_id LONGTEXT,
    resource_reference VARCHAR(36) NOT NULL,
    resource_descriptor_digest VARCHAR(71) NOT NULL,
    principal_class VARCHAR(256) NOT NULL,
    agent_binding_digest VARCHAR(71) NOT NULL,
    computer_binding_digest VARCHAR(71) NOT NULL,
    physical_resource_lock_id VARCHAR(71) NOT NULL,
    policy_digest VARCHAR(71) NOT NULL,
    limits_digest VARCHAR(71) NOT NULL,
    predicate_count BIGINT NOT NULL,
    computer_output_flow_id VARCHAR(256) NOT NULL,
    concurrency BIGINT NOT NULL,
    plan_commitment VARCHAR(76) NOT NULL UNIQUE,
    fingerprint VARCHAR(16) NOT NULL,
    request_schema_id VARCHAR(256) NOT NULL,
    computer_allowance BIGINT NOT NULL,
    delegation_lifetime_seconds BIGINT NOT NULL,
    issued_at VARCHAR(24) NOT NULL,
    expires_at VARCHAR(24) NOT NULL,
    state_changed_at VARCHAR(24) NOT NULL,
    approved_at VARCHAR(24),
    consumed_at VARCHAR(24),
    job_id VARCHAR(36) UNIQUE,
    run_id VARCHAR(36) UNIQUE,
    delegation_id VARCHAR(36) UNIQUE,
    invalidation_code VARCHAR(256),
    response_construction_json LONGTEXT,
    response_construction_display_digest VARCHAR(71),
    remote_channel_json LONGTEXT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX sequential_challenge_expiry ON agent_run_sequential_supervised_challenges (state,
    expires_at,
    challenge_id)
/
CREATE INDEX direct_challenge_expiry ON computer_supervised_challenges (state,
    expires_at,
    challenge_id)
/
CREATE TRIGGER sequential_challenge_shape_ins BEFORE INSERT ON agent_run_sequential_supervised_challenges FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((NEW.schema_id IN ('agent.run.supervised_challenge.sequential_trusted_host.v1',
                'agent.run.remote_channel.supervised_challenge.v1') AND NEW.schema_version=1
            AND NEW.warning_id='agent.run.warning.trusted_host_delegation.v1'
            AND NEW.response_construction_json IS NULL AND NEW.response_construction_display_digest IS NULL
            AND (NEW.invalidation_code IS NULL OR NEW.invalidation_code<>'response_construction_changed'))
        OR (NEW.schema_id='agent.run.supervised_challenge.sequential_trusted_host.v2' AND NEW.schema_version=2
            AND NEW.warning_id='agent.run.warning.trusted_host_delegation.v2'
            AND NEW.response_construction_json IS NOT NULL
            AND ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.response_construction_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.response_construction_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object')
            AND REGEXP_LIKE(NEW.response_construction_display_digest,'^sha256:[0-9a-f]{64}$','c')))
        AND ((NEW.command_origin IN ('local.cli','local.http') AND NEW.actor_id='local.node.operator'
                AND NEW.schema_id<>'agent.run.remote_channel.supervised_challenge.v1' AND NEW.remote_channel_json IS NULL)
            OR (NEW.command_origin='remote.channel' AND REGEXP_LIKE(NEW.actor_id,'^remote[.]channel:[0-9a-f]{64}$','c')
                AND NEW.schema_id='agent.run.remote_channel.supervised_challenge.v1'
                AND ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$.host_generation')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$.host_generation')) COLLATE utf8mb4_0900_bin)) END)='string')
                AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$.host_generation')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.remote_channel_json, '$.host_generation')) COLLATE utf8mb4_0900_bin) END)=NEW.host_generation_id))
        AND ((NEW.command_origin IN ('local.cli','local.http') AND NEW.presenter_session_id IS NULL
                AND NEW.presenter_id='agent.run.presenter.local_cli_controlling_tty.v1'
                AND NEW.approval_method='agent.run.approval.controlling_tty_exact_phrase.v1')
            OR (NEW.command_origin='local.http' AND NEW.presenter_session_id IS NOT NULL
                AND NEW.presenter_id='agent.run.presenter.local_web_shell.v1'
                AND NEW.approval_method='agent.run.approval.local_web_shell_explicit_action.v1')
            OR (NEW.command_origin='remote.channel' AND NEW.presenter_session_id IS NOT NULL
                AND NEW.presenter_id='agent.run.presenter.remote_channel.v1'
                AND NEW.approval_method='exact_remote_channel_control'))
        AND ((NEW.memory_mode='disabled' AND NEW.memory_plugin_id IS NULL AND NEW.memory_recall_provider_id IS NULL
                AND NEW.memory_observe_provider_id IS NULL AND NEW.memory_scope_id IS NULL)
            OR (NEW.memory_mode='bound' AND NEW.memory_plugin_id IS NOT NULL AND NEW.memory_recall_provider_id IS NOT NULL
                AND NEW.memory_observe_provider_id IS NOT NULL AND NEW.memory_scope_id IS NOT NULL))
        AND NEW.command_name='kernel.agent_runs.invoke'
        AND NEW.request_schema_id<>'agent.run.contextual.request.v1'
        AND REGEXP_LIKE(NEW.presenter_nonce,'^[A-Za-z0-9_-]{43}$','c')
        AND REGEXP_LIKE(NEW.plan_commitment,'^hmac-sha256:[0-9a-f]{64}$','c')
        AND NEW.fingerprint=SUBSTR(NEW.plan_commitment,13,16)
        AND (NEW.invalidation_code IS NULL OR NEW.invalidation_code IN ('expired','generation_changed',
            'agent_binding_changed','computer_binding_changed','policy_changed','limits_changed','predicate_changed',
            'presenter_denied','replaced','memory_owner_unavailable','response_construction_changed'))
        AND NEW.state IN ('prepared','approved','consumed','expired','invalidated')
        AND NEW.predicate_count BETWEEN 1 AND 16 AND NEW.concurrency=1
        AND NEW.computer_allowance BETWEEN 1 AND 9007199254740991
        AND NEW.delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991
        AND NEW.state_changed_at>=NEW.issued_at AND NEW.issued_at<NEW.expires_at;
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20019,MESSAGE_TEXT='Run challenge projection is inconsistent'; END IF;
    IF NEW.response_construction_json IS NOT NULL
        AND OCTET_LENGTH(NEW.response_construction_json) NOT BETWEEN 2 AND 262144 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20019,MESSAGE_TEXT='Run challenge display exceeds its contract';
    END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (NEW.state='prepared' AND NEW.state_changed_at=NEW.issued_at AND NEW.approved_at IS NULL AND NEW.consumed_at IS NULL
            AND NEW.job_id IS NULL AND NEW.run_id IS NULL AND NEW.delegation_id IS NULL AND NEW.invalidation_code IS NULL)
        OR (NEW.state='approved' AND NEW.approved_at=NEW.state_changed_at AND NEW.approved_at<NEW.expires_at
            AND NEW.consumed_at IS NULL AND NEW.job_id IS NULL AND NEW.run_id IS NULL
            AND NEW.delegation_id IS NULL AND NEW.invalidation_code IS NULL)
        OR (NEW.state='consumed' AND NEW.consumed_at=NEW.state_changed_at AND NEW.approved_at<=NEW.consumed_at
            AND NEW.consumed_at<NEW.expires_at AND NEW.job_id IS NOT NULL AND NEW.run_id IS NOT NULL
            AND NEW.delegation_id IS NOT NULL AND NEW.invalidation_code IS NULL)
        OR (NEW.state='expired' AND NEW.state_changed_at>=NEW.expires_at AND NEW.consumed_at IS NULL
            AND NEW.job_id IS NULL AND NEW.run_id IS NULL AND NEW.delegation_id IS NULL
            AND NEW.invalidation_code='expired' AND (NEW.approved_at IS NULL OR NEW.approved_at<=NEW.state_changed_at))
        OR (NEW.state='invalidated' AND NEW.consumed_at IS NULL AND NEW.job_id IS NULL AND NEW.run_id IS NULL
            AND NEW.delegation_id IS NULL AND NEW.invalidation_code IS NOT NULL AND NEW.invalidation_code<>'expired'
            AND NEW.state_changed_at<NEW.expires_at AND (NEW.approved_at IS NULL OR NEW.approved_at<=NEW.state_changed_at)
            AND (NEW.invalidation_code<>'memory_owner_unavailable' OR NEW.memory_mode='bound'));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20019,MESSAGE_TEXT='Run challenge state is inconsistent'; END IF;
END
/
CREATE TRIGGER sequential_challenge_shape_upd BEFORE UPDATE ON agent_run_sequential_supervised_challenges FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((NEW.schema_id IN ('agent.run.supervised_challenge.sequential_trusted_host.v1',
                'agent.run.remote_channel.supervised_challenge.v1') AND NEW.schema_version=1
            AND NEW.warning_id='agent.run.warning.trusted_host_delegation.v1'
            AND NEW.response_construction_json IS NULL AND NEW.response_construction_display_digest IS NULL
            AND (NEW.invalidation_code IS NULL OR NEW.invalidation_code<>'response_construction_changed'))
        OR (NEW.schema_id='agent.run.supervised_challenge.sequential_trusted_host.v2' AND NEW.schema_version=2
            AND NEW.warning_id='agent.run.warning.trusted_host_delegation.v2'
            AND NEW.response_construction_json IS NOT NULL
            AND ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.response_construction_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.response_construction_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object')
            AND REGEXP_LIKE(NEW.response_construction_display_digest,'^sha256:[0-9a-f]{64}$','c')))
        AND ((NEW.command_origin IN ('local.cli','local.http') AND NEW.actor_id='local.node.operator'
                AND NEW.schema_id<>'agent.run.remote_channel.supervised_challenge.v1' AND NEW.remote_channel_json IS NULL)
            OR (NEW.command_origin='remote.channel' AND REGEXP_LIKE(NEW.actor_id,'^remote[.]channel:[0-9a-f]{64}$','c')
                AND NEW.schema_id='agent.run.remote_channel.supervised_challenge.v1'
                AND ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$.host_generation')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$.host_generation')) COLLATE utf8mb4_0900_bin)) END)='string')
                AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.remote_channel_json, '$.host_generation')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.remote_channel_json, '$.host_generation')) COLLATE utf8mb4_0900_bin) END)=NEW.host_generation_id))
        AND ((NEW.command_origin IN ('local.cli','local.http') AND NEW.presenter_session_id IS NULL
                AND NEW.presenter_id='agent.run.presenter.local_cli_controlling_tty.v1'
                AND NEW.approval_method='agent.run.approval.controlling_tty_exact_phrase.v1')
            OR (NEW.command_origin='local.http' AND NEW.presenter_session_id IS NOT NULL
                AND NEW.presenter_id='agent.run.presenter.local_web_shell.v1'
                AND NEW.approval_method='agent.run.approval.local_web_shell_explicit_action.v1')
            OR (NEW.command_origin='remote.channel' AND NEW.presenter_session_id IS NOT NULL
                AND NEW.presenter_id='agent.run.presenter.remote_channel.v1'
                AND NEW.approval_method='exact_remote_channel_control'))
        AND ((NEW.memory_mode='disabled' AND NEW.memory_plugin_id IS NULL AND NEW.memory_recall_provider_id IS NULL
                AND NEW.memory_observe_provider_id IS NULL AND NEW.memory_scope_id IS NULL)
            OR (NEW.memory_mode='bound' AND NEW.memory_plugin_id IS NOT NULL AND NEW.memory_recall_provider_id IS NOT NULL
                AND NEW.memory_observe_provider_id IS NOT NULL AND NEW.memory_scope_id IS NOT NULL))
        AND NEW.command_name='kernel.agent_runs.invoke'
        AND NEW.request_schema_id<>'agent.run.contextual.request.v1'
        AND REGEXP_LIKE(NEW.presenter_nonce,'^[A-Za-z0-9_-]{43}$','c')
        AND REGEXP_LIKE(NEW.plan_commitment,'^hmac-sha256:[0-9a-f]{64}$','c')
        AND NEW.fingerprint=SUBSTR(NEW.plan_commitment,13,16)
        AND (NEW.invalidation_code IS NULL OR NEW.invalidation_code IN ('expired','generation_changed',
            'agent_binding_changed','computer_binding_changed','policy_changed','limits_changed','predicate_changed',
            'presenter_denied','replaced','memory_owner_unavailable','response_construction_changed'))
        AND NEW.state IN ('prepared','approved','consumed','expired','invalidated')
        AND NEW.predicate_count BETWEEN 1 AND 16 AND NEW.concurrency=1
        AND NEW.computer_allowance BETWEEN 1 AND 9007199254740991
        AND NEW.delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991
        AND NEW.state_changed_at>=NEW.issued_at AND NEW.issued_at<NEW.expires_at;
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20019,MESSAGE_TEXT='Run challenge projection is inconsistent'; END IF;
    IF NEW.response_construction_json IS NOT NULL
        AND OCTET_LENGTH(NEW.response_construction_json) NOT BETWEEN 2 AND 262144 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20019,MESSAGE_TEXT='Run challenge display exceeds its contract';
    END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (NEW.state='prepared' AND NEW.state_changed_at=NEW.issued_at AND NEW.approved_at IS NULL AND NEW.consumed_at IS NULL
            AND NEW.job_id IS NULL AND NEW.run_id IS NULL AND NEW.delegation_id IS NULL AND NEW.invalidation_code IS NULL)
        OR (NEW.state='approved' AND NEW.approved_at=NEW.state_changed_at AND NEW.approved_at<NEW.expires_at
            AND NEW.consumed_at IS NULL AND NEW.job_id IS NULL AND NEW.run_id IS NULL
            AND NEW.delegation_id IS NULL AND NEW.invalidation_code IS NULL)
        OR (NEW.state='consumed' AND NEW.consumed_at=NEW.state_changed_at AND NEW.approved_at<=NEW.consumed_at
            AND NEW.consumed_at<NEW.expires_at AND NEW.job_id IS NOT NULL AND NEW.run_id IS NOT NULL
            AND NEW.delegation_id IS NOT NULL AND NEW.invalidation_code IS NULL)
        OR (NEW.state='expired' AND NEW.state_changed_at>=NEW.expires_at AND NEW.consumed_at IS NULL
            AND NEW.job_id IS NULL AND NEW.run_id IS NULL AND NEW.delegation_id IS NULL
            AND NEW.invalidation_code='expired' AND (NEW.approved_at IS NULL OR NEW.approved_at<=NEW.state_changed_at))
        OR (NEW.state='invalidated' AND NEW.consumed_at IS NULL AND NEW.job_id IS NULL AND NEW.run_id IS NULL
            AND NEW.delegation_id IS NULL AND NEW.invalidation_code IS NOT NULL AND NEW.invalidation_code<>'expired'
            AND NEW.state_changed_at<NEW.expires_at AND (NEW.approved_at IS NULL OR NEW.approved_at<=NEW.state_changed_at)
            AND (NEW.invalidation_code<>'memory_owner_unavailable' OR NEW.memory_mode='bound'));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20019,MESSAGE_TEXT='Run challenge state is inconsistent'; END IF;
END
/
CREATE TRIGGER sequential_challenge_transition BEFORE UPDATE ON agent_run_sequential_supervised_challenges FOR EACH ROW
BEGIN
DECLARE present BIGINT;

    IF (NEW.schema_id<>OLD.schema_id OR (NEW.schema_id IS NULL AND OLD.schema_id IS NOT NULL)
            OR (NEW.schema_id IS NOT NULL AND OLD.schema_id IS NULL))
        OR (NEW.schema_version<>OLD.schema_version OR (NEW.schema_version IS NULL AND OLD.schema_version IS NOT NULL)
            OR (NEW.schema_version IS NOT NULL AND OLD.schema_version IS NULL))
        OR (NEW.challenge_id<>OLD.challenge_id OR (NEW.challenge_id IS NULL AND OLD.challenge_id IS NOT NULL)
            OR (NEW.challenge_id IS NOT NULL AND OLD.challenge_id IS NULL))
        OR (NEW.invocation_id<>OLD.invocation_id OR (NEW.invocation_id IS NULL AND OLD.invocation_id IS NOT NULL)
            OR (NEW.invocation_id IS NOT NULL AND OLD.invocation_id IS NULL))
        OR (NEW.execution_profile<>OLD.execution_profile OR (NEW.execution_profile IS NULL AND OLD.execution_profile IS NOT NULL)
            OR (NEW.execution_profile IS NOT NULL AND OLD.execution_profile IS NULL))
        OR (NEW.actor_id<>OLD.actor_id OR (NEW.actor_id IS NULL AND OLD.actor_id IS NOT NULL)
            OR (NEW.actor_id IS NOT NULL AND OLD.actor_id IS NULL))
        OR (NEW.command_name<>OLD.command_name OR (NEW.command_name IS NULL AND OLD.command_name IS NOT NULL)
            OR (NEW.command_name IS NOT NULL AND OLD.command_name IS NULL))
        OR (NEW.command_origin<>OLD.command_origin OR (NEW.command_origin IS NULL AND OLD.command_origin IS NOT NULL)
            OR (NEW.command_origin IS NOT NULL AND OLD.command_origin IS NULL))
        OR (STRCMP(NEW.authority_scope,OLD.authority_scope)<>0 OR (NEW.authority_scope IS NULL AND OLD.authority_scope IS NOT NULL)
            OR (NEW.authority_scope IS NOT NULL AND OLD.authority_scope IS NULL))
        OR (NEW.presenter_id<>OLD.presenter_id OR (NEW.presenter_id IS NULL AND OLD.presenter_id IS NOT NULL)
            OR (NEW.presenter_id IS NOT NULL AND OLD.presenter_id IS NULL))
        OR (NEW.approval_method<>OLD.approval_method OR (NEW.approval_method IS NULL AND OLD.approval_method IS NOT NULL)
            OR (NEW.approval_method IS NOT NULL AND OLD.approval_method IS NULL))
        OR (NEW.warning_id<>OLD.warning_id OR (NEW.warning_id IS NULL AND OLD.warning_id IS NOT NULL)
            OR (NEW.warning_id IS NOT NULL AND OLD.warning_id IS NULL))
        OR (NEW.presenter_nonce<>OLD.presenter_nonce OR (NEW.presenter_nonce IS NULL AND OLD.presenter_nonce IS NOT NULL)
            OR (NEW.presenter_nonce IS NOT NULL AND OLD.presenter_nonce IS NULL))
        OR (NEW.presenter_session_id<>OLD.presenter_session_id OR (NEW.presenter_session_id IS NULL AND OLD.presenter_session_id IS NOT NULL)
            OR (NEW.presenter_session_id IS NOT NULL AND OLD.presenter_session_id IS NULL))
        OR (NEW.host_generation_id<>OLD.host_generation_id OR (NEW.host_generation_id IS NULL AND OLD.host_generation_id IS NOT NULL)
            OR (NEW.host_generation_id IS NOT NULL AND OLD.host_generation_id IS NULL))
        OR (STRCMP(NEW.agent_provider_id,OLD.agent_provider_id)<>0 OR (NEW.agent_provider_id IS NULL AND OLD.agent_provider_id IS NOT NULL)
            OR (NEW.agent_provider_id IS NOT NULL AND OLD.agent_provider_id IS NULL))
        OR (STRCMP(NEW.agent_provider_plugin_id,OLD.agent_provider_plugin_id)<>0 OR (NEW.agent_provider_plugin_id IS NULL AND OLD.agent_provider_plugin_id IS NOT NULL)
            OR (NEW.agent_provider_plugin_id IS NOT NULL AND OLD.agent_provider_plugin_id IS NULL))
        OR (NEW.agent_runtime_artifact_revision<>OLD.agent_runtime_artifact_revision OR (NEW.agent_runtime_artifact_revision IS NULL AND OLD.agent_runtime_artifact_revision IS NOT NULL)
            OR (NEW.agent_runtime_artifact_revision IS NOT NULL AND OLD.agent_runtime_artifact_revision IS NULL))
        OR (STRCMP(NEW.model_provider_id,OLD.model_provider_id)<>0 OR (NEW.model_provider_id IS NULL AND OLD.model_provider_id IS NOT NULL)
            OR (NEW.model_provider_id IS NOT NULL AND OLD.model_provider_id IS NULL))
        OR (STRCMP(NEW.model_provider_plugin_id,OLD.model_provider_plugin_id)<>0 OR (NEW.model_provider_plugin_id IS NULL AND OLD.model_provider_plugin_id IS NOT NULL)
            OR (NEW.model_provider_plugin_id IS NOT NULL AND OLD.model_provider_plugin_id IS NULL))
        OR (STRCMP(NEW.model_id,OLD.model_id)<>0 OR (NEW.model_id IS NULL AND OLD.model_id IS NOT NULL)
            OR (NEW.model_id IS NOT NULL AND OLD.model_id IS NULL))
        OR (NEW.model_provider_class<>OLD.model_provider_class OR (NEW.model_provider_class IS NULL AND OLD.model_provider_class IS NOT NULL)
            OR (NEW.model_provider_class IS NOT NULL AND OLD.model_provider_class IS NULL))
        OR (NEW.model_data_egress_class<>OLD.model_data_egress_class OR (NEW.model_data_egress_class IS NULL AND OLD.model_data_egress_class IS NOT NULL)
            OR (NEW.model_data_egress_class IS NOT NULL AND OLD.model_data_egress_class IS NULL))
        OR (NEW.memory_mode<>OLD.memory_mode OR (NEW.memory_mode IS NULL AND OLD.memory_mode IS NOT NULL)
            OR (NEW.memory_mode IS NOT NULL AND OLD.memory_mode IS NULL))
        OR (STRCMP(NEW.memory_plugin_id,OLD.memory_plugin_id)<>0 OR (NEW.memory_plugin_id IS NULL AND OLD.memory_plugin_id IS NOT NULL)
            OR (NEW.memory_plugin_id IS NOT NULL AND OLD.memory_plugin_id IS NULL))
        OR (STRCMP(NEW.memory_recall_provider_id,OLD.memory_recall_provider_id)<>0 OR (NEW.memory_recall_provider_id IS NULL AND OLD.memory_recall_provider_id IS NOT NULL)
            OR (NEW.memory_recall_provider_id IS NOT NULL AND OLD.memory_recall_provider_id IS NULL))
        OR (STRCMP(NEW.memory_observe_provider_id,OLD.memory_observe_provider_id)<>0 OR (NEW.memory_observe_provider_id IS NULL AND OLD.memory_observe_provider_id IS NOT NULL)
            OR (NEW.memory_observe_provider_id IS NOT NULL AND OLD.memory_observe_provider_id IS NULL))
        OR (STRCMP(NEW.memory_scope_id,OLD.memory_scope_id)<>0 OR (NEW.memory_scope_id IS NULL AND OLD.memory_scope_id IS NOT NULL)
            OR (NEW.memory_scope_id IS NOT NULL AND OLD.memory_scope_id IS NULL))
        OR (NEW.resource_reference<>OLD.resource_reference OR (NEW.resource_reference IS NULL AND OLD.resource_reference IS NOT NULL)
            OR (NEW.resource_reference IS NOT NULL AND OLD.resource_reference IS NULL))
        OR (NEW.resource_descriptor_digest<>OLD.resource_descriptor_digest OR (NEW.resource_descriptor_digest IS NULL AND OLD.resource_descriptor_digest IS NOT NULL)
            OR (NEW.resource_descriptor_digest IS NOT NULL AND OLD.resource_descriptor_digest IS NULL))
        OR (NEW.principal_class<>OLD.principal_class OR (NEW.principal_class IS NULL AND OLD.principal_class IS NOT NULL)
            OR (NEW.principal_class IS NOT NULL AND OLD.principal_class IS NULL))
        OR (NEW.agent_binding_digest<>OLD.agent_binding_digest OR (NEW.agent_binding_digest IS NULL AND OLD.agent_binding_digest IS NOT NULL)
            OR (NEW.agent_binding_digest IS NOT NULL AND OLD.agent_binding_digest IS NULL))
        OR (NEW.computer_binding_digest<>OLD.computer_binding_digest OR (NEW.computer_binding_digest IS NULL AND OLD.computer_binding_digest IS NOT NULL)
            OR (NEW.computer_binding_digest IS NOT NULL AND OLD.computer_binding_digest IS NULL))
        OR (NEW.physical_resource_lock_id<>OLD.physical_resource_lock_id OR (NEW.physical_resource_lock_id IS NULL AND OLD.physical_resource_lock_id IS NOT NULL)
            OR (NEW.physical_resource_lock_id IS NOT NULL AND OLD.physical_resource_lock_id IS NULL))
        OR (NEW.policy_digest<>OLD.policy_digest OR (NEW.policy_digest IS NULL AND OLD.policy_digest IS NOT NULL)
            OR (NEW.policy_digest IS NOT NULL AND OLD.policy_digest IS NULL))
        OR (NEW.limits_digest<>OLD.limits_digest OR (NEW.limits_digest IS NULL AND OLD.limits_digest IS NOT NULL)
            OR (NEW.limits_digest IS NOT NULL AND OLD.limits_digest IS NULL))
        OR (NEW.predicate_count<>OLD.predicate_count OR (NEW.predicate_count IS NULL AND OLD.predicate_count IS NOT NULL)
            OR (NEW.predicate_count IS NOT NULL AND OLD.predicate_count IS NULL))
        OR (NEW.computer_output_flow_id<>OLD.computer_output_flow_id OR (NEW.computer_output_flow_id IS NULL AND OLD.computer_output_flow_id IS NOT NULL)
            OR (NEW.computer_output_flow_id IS NOT NULL AND OLD.computer_output_flow_id IS NULL))
        OR (NEW.concurrency<>OLD.concurrency OR (NEW.concurrency IS NULL AND OLD.concurrency IS NOT NULL)
            OR (NEW.concurrency IS NOT NULL AND OLD.concurrency IS NULL))
        OR (NEW.plan_commitment<>OLD.plan_commitment OR (NEW.plan_commitment IS NULL AND OLD.plan_commitment IS NOT NULL)
            OR (NEW.plan_commitment IS NOT NULL AND OLD.plan_commitment IS NULL))
        OR (NEW.fingerprint<>OLD.fingerprint OR (NEW.fingerprint IS NULL AND OLD.fingerprint IS NOT NULL)
            OR (NEW.fingerprint IS NOT NULL AND OLD.fingerprint IS NULL))
        OR (NEW.request_schema_id<>OLD.request_schema_id OR (NEW.request_schema_id IS NULL AND OLD.request_schema_id IS NOT NULL)
            OR (NEW.request_schema_id IS NOT NULL AND OLD.request_schema_id IS NULL))
        OR (NEW.computer_allowance<>OLD.computer_allowance OR (NEW.computer_allowance IS NULL AND OLD.computer_allowance IS NOT NULL)
            OR (NEW.computer_allowance IS NOT NULL AND OLD.computer_allowance IS NULL))
        OR (NEW.delegation_lifetime_seconds<>OLD.delegation_lifetime_seconds OR (NEW.delegation_lifetime_seconds IS NULL AND OLD.delegation_lifetime_seconds IS NOT NULL)
            OR (NEW.delegation_lifetime_seconds IS NOT NULL AND OLD.delegation_lifetime_seconds IS NULL))
        OR (NEW.issued_at<>OLD.issued_at OR (NEW.issued_at IS NULL AND OLD.issued_at IS NOT NULL)
            OR (NEW.issued_at IS NOT NULL AND OLD.issued_at IS NULL))
        OR (NEW.expires_at<>OLD.expires_at OR (NEW.expires_at IS NULL AND OLD.expires_at IS NOT NULL)
            OR (NEW.expires_at IS NOT NULL AND OLD.expires_at IS NULL))
        OR (STRCMP(NEW.response_construction_json,OLD.response_construction_json)<>0 OR (NEW.response_construction_json IS NULL AND OLD.response_construction_json IS NOT NULL)
            OR (NEW.response_construction_json IS NOT NULL AND OLD.response_construction_json IS NULL))
        OR (NEW.response_construction_display_digest<>OLD.response_construction_display_digest OR (NEW.response_construction_display_digest IS NULL AND OLD.response_construction_display_digest IS NOT NULL)
            OR (NEW.response_construction_display_digest IS NOT NULL AND OLD.response_construction_display_digest IS NULL))
        OR (STRCMP(NEW.remote_channel_json,OLD.remote_channel_json)<>0 OR (NEW.remote_channel_json IS NULL AND OLD.remote_channel_json IS NOT NULL)
            OR (NEW.remote_channel_json IS NOT NULL AND OLD.remote_channel_json IS NULL))
        OR OLD.state IN ('consumed','expired','invalidated') OR NEW.state_changed_at<OLD.state_changed_at
        OR (OLD.state='prepared' AND NEW.state NOT IN ('approved','expired','invalidated'))
        OR (OLD.state='approved' AND NEW.state NOT IN ('consumed','expired','invalidated')) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20020,MESSAGE_TEXT='Run challenge transition is incoherent';
    END IF;
    IF NEW.state='consumed' THEN
        SELECT COUNT(*) INTO present FROM agent_run_sequential_delegations d
        JOIN jobs j ON j.id=d.job_id JOIN runs r ON r.id=d.run_id
        WHERE d.delegation_id=NEW.delegation_id AND d.challenge_id=NEW.challenge_id AND d.invocation_id=NEW.invocation_id
            AND d.job_id=NEW.job_id AND d.run_id=NEW.run_id AND j.state='running' AND r.state='running'
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.actor_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.actor_id')) COLLATE utf8mb4_0900_bin) END)=NEW.actor_id
            AND ((JSON_EXTRACT(d.delegation_scope_json, '$.remote_channel') IS NULL
                    AND NEW.remote_channel_json IS NULL)
                OR (CAST(JSON_EXTRACT(d.delegation_scope_json, '$.remote_channel') AS JSON) = CAST(NEW.remote_channel_json AS JSON)))
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.command_origin')) COLLATE utf8mb4_0900_bin) END)=NEW.command_origin
            AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.authority_scope')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.authority_scope')) COLLATE utf8mb4_0900_bin) END),NEW.authority_scope)=0
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.agent_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.agent_binding_digest')) COLLATE utf8mb4_0900_bin) END)=NEW.agent_binding_digest
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.computer_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.computer_binding_digest')) COLLATE utf8mb4_0900_bin) END)=NEW.computer_binding_digest
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.physical_resource_lock_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.physical_resource_lock_id')) COLLATE utf8mb4_0900_bin) END)=NEW.physical_resource_lock_id
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.policy_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.policy_digest')) COLLATE utf8mb4_0900_bin) END)=NEW.policy_digest
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.limits_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.limits_digest')) COLLATE utf8mb4_0900_bin) END)=NEW.limits_digest
            AND (JSON_VALUE(d.delegation_scope_json, '$.predicate_count' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))=NEW.predicate_count
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.plan_commitment')) COLLATE utf8mb4_0900_bin) END)=NEW.plan_commitment
            AND (JSON_VALUE(d.delegation_scope_json, '$.allowance_total' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))=NEW.computer_allowance
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.issued_at')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.issued_at')) COLLATE utf8mb4_0900_bin) END)=NEW.issued_at
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.approved_at')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.approved_at')) COLLATE utf8mb4_0900_bin) END)=NEW.approved_at
            AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.consumed_at')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.consumed_at')) COLLATE utf8mb4_0900_bin) END)=NEW.consumed_at
            AND CAST(REPLACE(REPLACE((CASE WHEN (JSON_TYPE(JSON_EXTRACT(d.delegation_scope_json, '$.expires_at')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(d.delegation_scope_json, '$.expires_at')) COLLATE utf8mb4_0900_bin) END),'T',' '),'Z','') AS DATETIME)
                = CAST(REPLACE(REPLACE(NEW.consumed_at,'T',' '),'Z','') AS DATETIME)
                    + INTERVAL NEW.delegation_lifetime_seconds SECOND;
        IF present<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20020,MESSAGE_TEXT='Consumed challenge lacks its exact lifecycle'; END IF;
    END IF;
END
/
CREATE TRIGGER direct_challenge_admission_insert BEFORE INSERT ON computer_supervised_challenges FOR EACH ROW
BEGIN
    DECLARE active_count BIGINT;
    DECLARE tuple_count BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Challenge writer gate is unavailable'; END IF;
    IF NEW.state IN ('prepared','approved') THEN
        SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')) INTO active_count;
        IF active_count>=256 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge active limit reached'; END IF;
        SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id)
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id) INTO tuple_count;
        IF tuple_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge tuple is already active'; END IF;
    END IF;
END
/
CREATE TRIGGER direct_challenge_admission_update BEFORE UPDATE ON computer_supervised_challenges FOR EACH ROW
BEGIN
    DECLARE active_count BIGINT;
    DECLARE tuple_count BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Challenge writer gate is unavailable'; END IF;
    IF NEW.state IN ('prepared','approved') THEN
        SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>OLD.challenge_id)
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')) INTO active_count;
        IF active_count>=256 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge active limit reached'; END IF;
        SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>OLD.challenge_id
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id)
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id) INTO tuple_count;
        IF tuple_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge tuple is already active'; END IF;
    END IF;
END
/
CREATE TRIGGER sequential_challenge_admission_insert BEFORE INSERT ON agent_run_sequential_supervised_challenges FOR EACH ROW
BEGIN
    DECLARE active_count BIGINT;
    DECLARE tuple_count BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Challenge writer gate is unavailable'; END IF;
    IF NEW.state IN ('prepared','approved') THEN
        SELECT (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved'))
             +(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')) INTO active_count;
        IF active_count>=256 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge active limit reached'; END IF;
        SELECT (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id)
             +(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id) INTO tuple_count;
        IF tuple_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge tuple is already active'; END IF;
    END IF;
END
/
CREATE TRIGGER sequential_challenge_admission_update BEFORE UPDATE ON agent_run_sequential_supervised_challenges FOR EACH ROW
BEGIN
    DECLARE active_count BIGINT;
    DECLARE tuple_count BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Challenge writer gate is unavailable'; END IF;
    IF NEW.state IN ('prepared','approved') THEN
        SELECT (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>OLD.challenge_id)
             +(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')) INTO active_count;
        IF active_count>=256 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge active limit reached'; END IF;
        SELECT (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>OLD.challenge_id
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id)
             +(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id) INTO tuple_count;
        IF tuple_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge tuple is already active'; END IF;
    END IF;
END
/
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
