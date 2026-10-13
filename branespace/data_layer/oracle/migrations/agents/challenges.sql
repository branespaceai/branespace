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
