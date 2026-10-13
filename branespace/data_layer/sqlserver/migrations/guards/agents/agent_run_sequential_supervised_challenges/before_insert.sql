CREATE TRIGGER agent_run_sequential_supervised_challenges_before_insert ON agent_run_sequential_supervised_challenges INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_challenge_admission_insert
 SET NOCOUNT ON;
DECLARE @g4e40beda_new_authority_scope nvarchar(max);
 DECLARE @g4e40beda_new_physical_resource_lock_id nvarchar(71);
 DECLARE @g4e40beda_new_state nvarchar(256);
 DECLARE @g4e40beda_active_count BIGINT;
 DECLARE @g4e40beda_tuple_count BIGINT;
 DECLARE g4e40beda_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[authority_scope],i.[physical_resource_lock_id],i.[state] FROM inserted i;
 OPEN g4e40beda_rows;
 FETCH NEXT FROM g4e40beda_rows INTO @g4e40beda_new_authority_scope,@g4e40beda_new_physical_resource_lock_id,@g4e40beda_new_state;
 WHILE @@FETCH_STATUS=0 BEGIN

    
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF @@ROWCOUNT<>1 BEGIN THROW 50021,'Challenge writer gate is unavailable',1; END;
    IF @g4e40beda_new_state IN ('prepared','approved') BEGIN
        SELECT @g4e40beda_active_count=(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved'))
             +(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')) ;
        IF @g4e40beda_active_count>=256 BEGIN THROW 50021,'Shared challenge active limit reached',1; END;
        SELECT @g4e40beda_tuple_count=(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=@g4e40beda_new_authority_scope AND physical_resource_lock_id=@g4e40beda_new_physical_resource_lock_id)
             +(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=@g4e40beda_new_authority_scope AND physical_resource_lock_id=@g4e40beda_new_physical_resource_lock_id) ;
        IF @g4e40beda_tuple_count<>0 BEGIN THROW 50021,'Shared challenge tuple is already active',1; END;
    END;
 g4e40beda_continue:
 FETCH NEXT FROM g4e40beda_rows INTO @g4e40beda_new_authority_scope,@g4e40beda_new_physical_resource_lock_id,@g4e40beda_new_state;
 END;
 CLOSE g4e40beda_rows;
 DEALLOCATE g4e40beda_rows;
-- sequential_challenge_shape_ins
 SET NOCOUNT ON;
DECLARE @g10814b86_new_actor_id nvarchar(256);
 DECLARE @g10814b86_new_approval_method nvarchar(256);
 DECLARE @g10814b86_new_approved_at nvarchar(24);
 DECLARE @g10814b86_new_command_name nvarchar(256);
 DECLARE @g10814b86_new_command_origin nvarchar(256);
 DECLARE @g10814b86_new_computer_allowance BIGINT;
 DECLARE @g10814b86_new_concurrency BIGINT;
 DECLARE @g10814b86_new_consumed_at nvarchar(24);
 DECLARE @g10814b86_new_delegation_id nvarchar(36);
 DECLARE @g10814b86_new_delegation_lifetime_seconds BIGINT;
 DECLARE @g10814b86_new_expires_at nvarchar(24);
 DECLARE @g10814b86_new_fingerprint nvarchar(16);
 DECLARE @g10814b86_new_host_generation_id nvarchar(36);
 DECLARE @g10814b86_new_invalidation_code nvarchar(256);
 DECLARE @g10814b86_new_issued_at nvarchar(24);
 DECLARE @g10814b86_new_job_id nvarchar(36);
 DECLARE @g10814b86_new_memory_mode nvarchar(256);
 DECLARE @g10814b86_new_memory_observe_provider_id nvarchar(max);
 DECLARE @g10814b86_new_memory_plugin_id nvarchar(max);
 DECLARE @g10814b86_new_memory_recall_provider_id nvarchar(max);
 DECLARE @g10814b86_new_memory_scope_id nvarchar(max);
 DECLARE @g10814b86_new_plan_commitment nvarchar(76);
 DECLARE @g10814b86_new_predicate_count BIGINT;
 DECLARE @g10814b86_new_presenter_id nvarchar(256);
 DECLARE @g10814b86_new_presenter_nonce nvarchar(43);
 DECLARE @g10814b86_new_presenter_session_id nvarchar(36);
 DECLARE @g10814b86_new_remote_channel_json nvarchar(max);
 DECLARE @g10814b86_new_request_schema_id nvarchar(256);
 DECLARE @g10814b86_new_response_construction_display_digest nvarchar(71);
 DECLARE @g10814b86_new_response_construction_json nvarchar(max);
 DECLARE @g10814b86_new_run_id nvarchar(36);
 DECLARE @g10814b86_new_schema_id nvarchar(256);
 DECLARE @g10814b86_new_schema_version BIGINT;
 DECLARE @g10814b86_new_state nvarchar(256);
 DECLARE @g10814b86_new_state_changed_at nvarchar(24);
 DECLARE @g10814b86_new_warning_id nvarchar(256);
 DECLARE @g10814b86_valid BIGINT;
 DECLARE g10814b86_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[actor_id],i.[approval_method],i.[approved_at],i.[command_name],i.[command_origin],i.[computer_allowance],i.[concurrency],i.[consumed_at],i.[delegation_id],i.[delegation_lifetime_seconds],i.[expires_at],i.[fingerprint],i.[host_generation_id],i.[invalidation_code],i.[issued_at],i.[job_id],i.[memory_mode],i.[memory_observe_provider_id],i.[memory_plugin_id],i.[memory_recall_provider_id],i.[memory_scope_id],i.[plan_commitment],i.[predicate_count],i.[presenter_id],i.[presenter_nonce],i.[presenter_session_id],i.[remote_channel_json],i.[request_schema_id],i.[response_construction_display_digest],i.[response_construction_json],i.[run_id],i.[schema_id],i.[schema_version],i.[state],i.[state_changed_at],i.[warning_id] FROM inserted i;
 OPEN g10814b86_rows;
 FETCH NEXT FROM g10814b86_rows INTO @g10814b86_new_actor_id,@g10814b86_new_approval_method,@g10814b86_new_approved_at,@g10814b86_new_command_name,@g10814b86_new_command_origin,@g10814b86_new_computer_allowance,@g10814b86_new_concurrency,@g10814b86_new_consumed_at,@g10814b86_new_delegation_id,@g10814b86_new_delegation_lifetime_seconds,@g10814b86_new_expires_at,@g10814b86_new_fingerprint,@g10814b86_new_host_generation_id,@g10814b86_new_invalidation_code,@g10814b86_new_issued_at,@g10814b86_new_job_id,@g10814b86_new_memory_mode,@g10814b86_new_memory_observe_provider_id,@g10814b86_new_memory_plugin_id,@g10814b86_new_memory_recall_provider_id,@g10814b86_new_memory_scope_id,@g10814b86_new_plan_commitment,@g10814b86_new_predicate_count,@g10814b86_new_presenter_id,@g10814b86_new_presenter_nonce,@g10814b86_new_presenter_session_id,@g10814b86_new_remote_channel_json,@g10814b86_new_request_schema_id,@g10814b86_new_response_construction_display_digest,@g10814b86_new_response_construction_json,@g10814b86_new_run_id,@g10814b86_new_schema_id,@g10814b86_new_schema_version,@g10814b86_new_state,@g10814b86_new_state_changed_at,@g10814b86_new_warning_id;
 WHILE @@FETCH_STATUS=0 BEGIN


    SELECT @g10814b86_valid=COUNT(*) WHERE
        ((@g10814b86_new_schema_id IN ('agent.run.supervised_challenge.sequential_trusted_host.v1',
                'agent.run.remote_channel.supervised_challenge.v1') AND @g10814b86_new_schema_version=1
            AND @g10814b86_new_warning_id='agent.run.warning.trusted_host_delegation.v1'
            AND @g10814b86_new_response_construction_json IS NULL AND @g10814b86_new_response_construction_display_digest IS NULL
            AND (@g10814b86_new_invalidation_code IS NULL OR @g10814b86_new_invalidation_code<>'response_construction_changed'))
        OR (@g10814b86_new_schema_id='agent.run.supervised_challenge.sequential_trusted_host.v2' AND @g10814b86_new_schema_version=2
            AND @g10814b86_new_warning_id='agent.run.warning.trusted_host_delegation.v2'
            AND @g10814b86_new_response_construction_json IS NOT NULL
            AND ((CASE ((CASE [__core__].core_json_type(@g10814b86_new_response_construction_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g10814b86_new_response_construction_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='object')
            AND REGEXP_LIKE(@g10814b86_new_response_construction_display_digest,'^sha256:[0-9a-f]{64}$','c')))
        AND ((@g10814b86_new_command_origin IN ('local.cli','local.http') AND @g10814b86_new_actor_id='local.node.operator'
                AND @g10814b86_new_schema_id<>'agent.run.remote_channel.supervised_challenge.v1' AND @g10814b86_new_remote_channel_json IS NULL)
            OR (@g10814b86_new_command_origin='remote.channel' AND REGEXP_LIKE(@g10814b86_new_actor_id,'^remote\.channel:[0-9a-f]{64}$','c')
                AND @g10814b86_new_schema_id='agent.run.remote_channel.supervised_challenge.v1'
                AND ((CASE ((CASE [__core__].core_json_type(@g10814b86_new_remote_channel_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g10814b86_new_remote_channel_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='object' AND (CASE ((CASE [__core__].core_json_type(@g10814b86_new_remote_channel_json,N'$',N'host_generation') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g10814b86_new_remote_channel_json,N'$',N'host_generation') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string')
                AND (CASE WHEN ((CASE [__core__].core_json_type(@g10814b86_new_remote_channel_json,N'$',N'host_generation') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g10814b86_new_remote_channel_json,N'$',N'host_generation',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@g10814b86_new_host_generation_id))
        AND ((@g10814b86_new_command_origin IN ('local.cli','local.http') AND @g10814b86_new_presenter_session_id IS NULL
                AND @g10814b86_new_presenter_id='agent.run.presenter.local_cli_controlling_tty.v1'
                AND @g10814b86_new_approval_method='agent.run.approval.controlling_tty_exact_phrase.v1')
            OR (@g10814b86_new_command_origin='local.http' AND @g10814b86_new_presenter_session_id IS NOT NULL
                AND @g10814b86_new_presenter_id='agent.run.presenter.local_web_shell.v1'
                AND @g10814b86_new_approval_method='agent.run.approval.local_web_shell_explicit_action.v1')
            OR (@g10814b86_new_command_origin='remote.channel' AND @g10814b86_new_presenter_session_id IS NOT NULL
                AND @g10814b86_new_presenter_id='agent.run.presenter.remote_channel.v1'
                AND @g10814b86_new_approval_method='exact_remote_channel_control'))
        AND ((@g10814b86_new_memory_mode='disabled' AND @g10814b86_new_memory_plugin_id IS NULL AND @g10814b86_new_memory_recall_provider_id IS NULL
                AND @g10814b86_new_memory_observe_provider_id IS NULL AND @g10814b86_new_memory_scope_id IS NULL)
            OR (@g10814b86_new_memory_mode='bound' AND @g10814b86_new_memory_plugin_id IS NOT NULL AND @g10814b86_new_memory_recall_provider_id IS NOT NULL
                AND @g10814b86_new_memory_observe_provider_id IS NOT NULL AND @g10814b86_new_memory_scope_id IS NOT NULL))
        AND @g10814b86_new_command_name='kernel.agent_runs.invoke'
        AND @g10814b86_new_request_schema_id<>'agent.run.contextual.request.v1'
        AND REGEXP_LIKE(@g10814b86_new_presenter_nonce,'^[A-Za-z0-9_-]{43}$','c')
        AND REGEXP_LIKE(@g10814b86_new_plan_commitment,'^hmac-sha256:[0-9a-f]{64}$','c')
        AND @g10814b86_new_fingerprint=SUBSTRING(@g10814b86_new_plan_commitment,13,16)
        AND (@g10814b86_new_invalidation_code IS NULL OR @g10814b86_new_invalidation_code IN ('expired','generation_changed',
            'agent_binding_changed','computer_binding_changed','policy_changed','limits_changed','predicate_changed',
            'presenter_denied','replaced','memory_owner_unavailable','response_construction_changed'))
        AND @g10814b86_new_state IN ('prepared','approved','consumed','expired','invalidated')
        AND @g10814b86_new_predicate_count BETWEEN 1 AND 16 AND @g10814b86_new_concurrency=1
        AND @g10814b86_new_computer_allowance BETWEEN 1 AND 9007199254740991
        AND @g10814b86_new_delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991
        AND @g10814b86_new_state_changed_at>=@g10814b86_new_issued_at AND @g10814b86_new_issued_at<@g10814b86_new_expires_at;
    IF @g10814b86_valid<>1 BEGIN THROW 50019,'Run challenge projection is inconsistent',1; END;
    IF @g10814b86_new_response_construction_json IS NOT NULL
        AND DATALENGTH(CONVERT(varchar(max),@g10814b86_new_response_construction_json COLLATE Latin1_General_100_BIN2_UTF8)) NOT BETWEEN 2 AND 262144 BEGIN
        THROW 50019,'Run challenge display exceeds its contract',1;
    END;
    SELECT @g10814b86_valid=COUNT(*) WHERE
        (@g10814b86_new_state='prepared' AND @g10814b86_new_state_changed_at=@g10814b86_new_issued_at AND @g10814b86_new_approved_at IS NULL AND @g10814b86_new_consumed_at IS NULL
            AND @g10814b86_new_job_id IS NULL AND @g10814b86_new_run_id IS NULL AND @g10814b86_new_delegation_id IS NULL AND @g10814b86_new_invalidation_code IS NULL)
        OR (@g10814b86_new_state='approved' AND @g10814b86_new_approved_at=@g10814b86_new_state_changed_at AND @g10814b86_new_approved_at<@g10814b86_new_expires_at
            AND @g10814b86_new_consumed_at IS NULL AND @g10814b86_new_job_id IS NULL AND @g10814b86_new_run_id IS NULL
            AND @g10814b86_new_delegation_id IS NULL AND @g10814b86_new_invalidation_code IS NULL)
        OR (@g10814b86_new_state='consumed' AND @g10814b86_new_consumed_at=@g10814b86_new_state_changed_at AND @g10814b86_new_approved_at<=@g10814b86_new_consumed_at
            AND @g10814b86_new_consumed_at<@g10814b86_new_expires_at AND @g10814b86_new_job_id IS NOT NULL AND @g10814b86_new_run_id IS NOT NULL
            AND @g10814b86_new_delegation_id IS NOT NULL AND @g10814b86_new_invalidation_code IS NULL)
        OR (@g10814b86_new_state='expired' AND @g10814b86_new_state_changed_at>=@g10814b86_new_expires_at AND @g10814b86_new_consumed_at IS NULL
            AND @g10814b86_new_job_id IS NULL AND @g10814b86_new_run_id IS NULL AND @g10814b86_new_delegation_id IS NULL
            AND @g10814b86_new_invalidation_code='expired' AND (@g10814b86_new_approved_at IS NULL OR @g10814b86_new_approved_at<=@g10814b86_new_state_changed_at))
        OR (@g10814b86_new_state='invalidated' AND @g10814b86_new_consumed_at IS NULL AND @g10814b86_new_job_id IS NULL AND @g10814b86_new_run_id IS NULL
            AND @g10814b86_new_delegation_id IS NULL AND @g10814b86_new_invalidation_code IS NOT NULL AND @g10814b86_new_invalidation_code<>'expired'
            AND @g10814b86_new_state_changed_at<@g10814b86_new_expires_at AND (@g10814b86_new_approved_at IS NULL OR @g10814b86_new_approved_at<=@g10814b86_new_state_changed_at)
            AND (@g10814b86_new_invalidation_code<>'memory_owner_unavailable' OR @g10814b86_new_memory_mode='bound'));
    IF @g10814b86_valid<>1 BEGIN THROW 50019,'Run challenge state is inconsistent',1; END;
 g10814b86_continue:
 FETCH NEXT FROM g10814b86_rows INTO @g10814b86_new_actor_id,@g10814b86_new_approval_method,@g10814b86_new_approved_at,@g10814b86_new_command_name,@g10814b86_new_command_origin,@g10814b86_new_computer_allowance,@g10814b86_new_concurrency,@g10814b86_new_consumed_at,@g10814b86_new_delegation_id,@g10814b86_new_delegation_lifetime_seconds,@g10814b86_new_expires_at,@g10814b86_new_fingerprint,@g10814b86_new_host_generation_id,@g10814b86_new_invalidation_code,@g10814b86_new_issued_at,@g10814b86_new_job_id,@g10814b86_new_memory_mode,@g10814b86_new_memory_observe_provider_id,@g10814b86_new_memory_plugin_id,@g10814b86_new_memory_recall_provider_id,@g10814b86_new_memory_scope_id,@g10814b86_new_plan_commitment,@g10814b86_new_predicate_count,@g10814b86_new_presenter_id,@g10814b86_new_presenter_nonce,@g10814b86_new_presenter_session_id,@g10814b86_new_remote_channel_json,@g10814b86_new_request_schema_id,@g10814b86_new_response_construction_display_digest,@g10814b86_new_response_construction_json,@g10814b86_new_run_id,@g10814b86_new_schema_id,@g10814b86_new_schema_version,@g10814b86_new_state,@g10814b86_new_state_changed_at,@g10814b86_new_warning_id;
 END;
 CLOSE g10814b86_rows;
 DEALLOCATE g10814b86_rows;
INSERT INTO agent_run_sequential_supervised_challenges ([schema_id],[schema_version],[challenge_id],[invocation_id],[execution_profile],[state],[actor_id],[command_name],[command_origin],[authority_scope],[presenter_id],[approval_method],[warning_id],[presenter_nonce],[presenter_session_id],[host_generation_id],[agent_provider_id],[agent_provider_plugin_id],[agent_runtime_artifact_revision],[model_provider_id],[model_provider_plugin_id],[model_id],[model_provider_class],[model_data_egress_class],[memory_mode],[memory_plugin_id],[memory_recall_provider_id],[memory_observe_provider_id],[memory_scope_id],[resource_reference],[resource_descriptor_digest],[principal_class],[agent_binding_digest],[computer_binding_digest],[physical_resource_lock_id],[policy_digest],[limits_digest],[predicate_count],[computer_output_flow_id],[concurrency],[plan_commitment],[fingerprint],[request_schema_id],[computer_allowance],[delegation_lifetime_seconds],[issued_at],[expires_at],[state_changed_at],[approved_at],[consumed_at],[job_id],[run_id],[delegation_id],[invalidation_code],[response_construction_json],[response_construction_display_digest],[remote_channel_json]) SELECT [schema_id],[schema_version],[challenge_id],[invocation_id],[execution_profile],[state],[actor_id],[command_name],[command_origin],[authority_scope],[presenter_id],[approval_method],[warning_id],[presenter_nonce],[presenter_session_id],[host_generation_id],[agent_provider_id],[agent_provider_plugin_id],[agent_runtime_artifact_revision],[model_provider_id],[model_provider_plugin_id],[model_id],[model_provider_class],[model_data_egress_class],[memory_mode],[memory_plugin_id],[memory_recall_provider_id],[memory_observe_provider_id],[memory_scope_id],[resource_reference],[resource_descriptor_digest],[principal_class],[agent_binding_digest],[computer_binding_digest],[physical_resource_lock_id],[policy_digest],[limits_digest],[predicate_count],[computer_output_flow_id],[concurrency],[plan_commitment],[fingerprint],[request_schema_id],[computer_allowance],[delegation_lifetime_seconds],[issued_at],[expires_at],[state_changed_at],[approved_at],[consumed_at],[job_id],[run_id],[delegation_id],[invalidation_code],[response_construction_json],[response_construction_display_digest],[remote_channel_json] FROM inserted;
END
/
