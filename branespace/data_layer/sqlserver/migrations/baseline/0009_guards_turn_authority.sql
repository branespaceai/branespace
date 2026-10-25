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
CREATE TRIGGER agent_run_sequential_supervised_challenges_before_update ON agent_run_sequential_supervised_challenges INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_challenge_admission_update
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[challenge_id])=CONVERT(varbinary(max),d.[challenge_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @gc91c2686_new_authority_scope nvarchar(max);
 DECLARE @gc91c2686_new_physical_resource_lock_id nvarchar(71);
 DECLARE @gc91c2686_new_state nvarchar(256);
 DECLARE @gc91c2686_old_challenge_id nvarchar(36);
 DECLARE @gc91c2686_active_count BIGINT;
 DECLARE @gc91c2686_tuple_count BIGINT;
 DECLARE gc91c2686_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[authority_scope],i.[physical_resource_lock_id],i.[state],d.[challenge_id] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[challenge_id])=CONVERT(varbinary(max),d.[challenge_id]);
 OPEN gc91c2686_rows;
 FETCH NEXT FROM gc91c2686_rows INTO @gc91c2686_new_authority_scope,@gc91c2686_new_physical_resource_lock_id,@gc91c2686_new_state,@gc91c2686_old_challenge_id;
 WHILE @@FETCH_STATUS=0 BEGIN

    
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF @@ROWCOUNT<>1 BEGIN THROW 50021,'Challenge writer gate is unavailable',1; END;
    IF @gc91c2686_new_state IN ('prepared','approved') BEGIN
        SELECT @gc91c2686_active_count=(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>@gc91c2686_old_challenge_id)
             +(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')) ;
        IF @gc91c2686_active_count>=256 BEGIN THROW 50021,'Shared challenge active limit reached',1; END;
        SELECT @gc91c2686_tuple_count=(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>@gc91c2686_old_challenge_id
                    AND authority_scope=@gc91c2686_new_authority_scope AND physical_resource_lock_id=@gc91c2686_new_physical_resource_lock_id)
             +(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=@gc91c2686_new_authority_scope AND physical_resource_lock_id=@gc91c2686_new_physical_resource_lock_id) ;
        IF @gc91c2686_tuple_count<>0 BEGIN THROW 50021,'Shared challenge tuple is already active',1; END;
    END;
 gc91c2686_continue:
 FETCH NEXT FROM gc91c2686_rows INTO @gc91c2686_new_authority_scope,@gc91c2686_new_physical_resource_lock_id,@gc91c2686_new_state,@gc91c2686_old_challenge_id;
 END;
 CLOSE gc91c2686_rows;
 DEALLOCATE gc91c2686_rows;
-- sequential_challenge_shape_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[challenge_id])=CONVERT(varbinary(max),d.[challenge_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @gafe19cd7_new_actor_id nvarchar(256);
 DECLARE @gafe19cd7_new_approval_method nvarchar(256);
 DECLARE @gafe19cd7_new_approved_at nvarchar(24);
 DECLARE @gafe19cd7_new_command_name nvarchar(256);
 DECLARE @gafe19cd7_new_command_origin nvarchar(256);
 DECLARE @gafe19cd7_new_computer_allowance BIGINT;
 DECLARE @gafe19cd7_new_concurrency BIGINT;
 DECLARE @gafe19cd7_new_consumed_at nvarchar(24);
 DECLARE @gafe19cd7_new_delegation_id nvarchar(36);
 DECLARE @gafe19cd7_new_delegation_lifetime_seconds BIGINT;
 DECLARE @gafe19cd7_new_expires_at nvarchar(24);
 DECLARE @gafe19cd7_new_fingerprint nvarchar(16);
 DECLARE @gafe19cd7_new_host_generation_id nvarchar(36);
 DECLARE @gafe19cd7_new_invalidation_code nvarchar(256);
 DECLARE @gafe19cd7_new_issued_at nvarchar(24);
 DECLARE @gafe19cd7_new_job_id nvarchar(36);
 DECLARE @gafe19cd7_new_memory_mode nvarchar(256);
 DECLARE @gafe19cd7_new_memory_observe_provider_id nvarchar(max);
 DECLARE @gafe19cd7_new_memory_plugin_id nvarchar(max);
 DECLARE @gafe19cd7_new_memory_recall_provider_id nvarchar(max);
 DECLARE @gafe19cd7_new_memory_scope_id nvarchar(max);
 DECLARE @gafe19cd7_new_plan_commitment nvarchar(76);
 DECLARE @gafe19cd7_new_predicate_count BIGINT;
 DECLARE @gafe19cd7_new_presenter_id nvarchar(256);
 DECLARE @gafe19cd7_new_presenter_nonce nvarchar(43);
 DECLARE @gafe19cd7_new_presenter_session_id nvarchar(36);
 DECLARE @gafe19cd7_new_remote_channel_json nvarchar(max);
 DECLARE @gafe19cd7_new_request_schema_id nvarchar(256);
 DECLARE @gafe19cd7_new_response_construction_display_digest nvarchar(71);
 DECLARE @gafe19cd7_new_response_construction_json nvarchar(max);
 DECLARE @gafe19cd7_new_run_id nvarchar(36);
 DECLARE @gafe19cd7_new_schema_id nvarchar(256);
 DECLARE @gafe19cd7_new_schema_version BIGINT;
 DECLARE @gafe19cd7_new_state nvarchar(256);
 DECLARE @gafe19cd7_new_state_changed_at nvarchar(24);
 DECLARE @gafe19cd7_new_warning_id nvarchar(256);
 DECLARE @gafe19cd7_valid BIGINT;
 DECLARE gafe19cd7_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[actor_id],i.[approval_method],i.[approved_at],i.[command_name],i.[command_origin],i.[computer_allowance],i.[concurrency],i.[consumed_at],i.[delegation_id],i.[delegation_lifetime_seconds],i.[expires_at],i.[fingerprint],i.[host_generation_id],i.[invalidation_code],i.[issued_at],i.[job_id],i.[memory_mode],i.[memory_observe_provider_id],i.[memory_plugin_id],i.[memory_recall_provider_id],i.[memory_scope_id],i.[plan_commitment],i.[predicate_count],i.[presenter_id],i.[presenter_nonce],i.[presenter_session_id],i.[remote_channel_json],i.[request_schema_id],i.[response_construction_display_digest],i.[response_construction_json],i.[run_id],i.[schema_id],i.[schema_version],i.[state],i.[state_changed_at],i.[warning_id] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[challenge_id])=CONVERT(varbinary(max),d.[challenge_id]);
 OPEN gafe19cd7_rows;
 FETCH NEXT FROM gafe19cd7_rows INTO @gafe19cd7_new_actor_id,@gafe19cd7_new_approval_method,@gafe19cd7_new_approved_at,@gafe19cd7_new_command_name,@gafe19cd7_new_command_origin,@gafe19cd7_new_computer_allowance,@gafe19cd7_new_concurrency,@gafe19cd7_new_consumed_at,@gafe19cd7_new_delegation_id,@gafe19cd7_new_delegation_lifetime_seconds,@gafe19cd7_new_expires_at,@gafe19cd7_new_fingerprint,@gafe19cd7_new_host_generation_id,@gafe19cd7_new_invalidation_code,@gafe19cd7_new_issued_at,@gafe19cd7_new_job_id,@gafe19cd7_new_memory_mode,@gafe19cd7_new_memory_observe_provider_id,@gafe19cd7_new_memory_plugin_id,@gafe19cd7_new_memory_recall_provider_id,@gafe19cd7_new_memory_scope_id,@gafe19cd7_new_plan_commitment,@gafe19cd7_new_predicate_count,@gafe19cd7_new_presenter_id,@gafe19cd7_new_presenter_nonce,@gafe19cd7_new_presenter_session_id,@gafe19cd7_new_remote_channel_json,@gafe19cd7_new_request_schema_id,@gafe19cd7_new_response_construction_display_digest,@gafe19cd7_new_response_construction_json,@gafe19cd7_new_run_id,@gafe19cd7_new_schema_id,@gafe19cd7_new_schema_version,@gafe19cd7_new_state,@gafe19cd7_new_state_changed_at,@gafe19cd7_new_warning_id;
 WHILE @@FETCH_STATUS=0 BEGIN


    SELECT @gafe19cd7_valid=COUNT(*) WHERE
        ((@gafe19cd7_new_schema_id IN ('agent.run.supervised_challenge.sequential_trusted_host.v1',
                'agent.run.remote_channel.supervised_challenge.v1') AND @gafe19cd7_new_schema_version=1
            AND @gafe19cd7_new_warning_id='agent.run.warning.trusted_host_delegation.v1'
            AND @gafe19cd7_new_response_construction_json IS NULL AND @gafe19cd7_new_response_construction_display_digest IS NULL
            AND (@gafe19cd7_new_invalidation_code IS NULL OR @gafe19cd7_new_invalidation_code<>'response_construction_changed'))
        OR (@gafe19cd7_new_schema_id='agent.run.supervised_challenge.sequential_trusted_host.v2' AND @gafe19cd7_new_schema_version=2
            AND @gafe19cd7_new_warning_id='agent.run.warning.trusted_host_delegation.v2'
            AND @gafe19cd7_new_response_construction_json IS NOT NULL
            AND ((CASE ((CASE [__core__].core_json_type(@gafe19cd7_new_response_construction_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gafe19cd7_new_response_construction_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='object')
            AND REGEXP_LIKE(@gafe19cd7_new_response_construction_display_digest,'^sha256:[0-9a-f]{64}$','c')))
        AND ((@gafe19cd7_new_command_origin IN ('local.cli','local.http') AND @gafe19cd7_new_actor_id='local.node.operator'
                AND @gafe19cd7_new_schema_id<>'agent.run.remote_channel.supervised_challenge.v1' AND @gafe19cd7_new_remote_channel_json IS NULL)
            OR (@gafe19cd7_new_command_origin='remote.channel' AND REGEXP_LIKE(@gafe19cd7_new_actor_id,'^remote\.channel:[0-9a-f]{64}$','c')
                AND @gafe19cd7_new_schema_id='agent.run.remote_channel.supervised_challenge.v1'
                AND ((CASE ((CASE [__core__].core_json_type(@gafe19cd7_new_remote_channel_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gafe19cd7_new_remote_channel_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='object' AND (CASE ((CASE [__core__].core_json_type(@gafe19cd7_new_remote_channel_json,N'$',N'host_generation') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gafe19cd7_new_remote_channel_json,N'$',N'host_generation') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string')
                AND (CASE WHEN ((CASE [__core__].core_json_type(@gafe19cd7_new_remote_channel_json,N'$',N'host_generation') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gafe19cd7_new_remote_channel_json,N'$',N'host_generation',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gafe19cd7_new_host_generation_id))
        AND ((@gafe19cd7_new_command_origin IN ('local.cli','local.http') AND @gafe19cd7_new_presenter_session_id IS NULL
                AND @gafe19cd7_new_presenter_id='agent.run.presenter.local_cli_controlling_tty.v1'
                AND @gafe19cd7_new_approval_method='agent.run.approval.controlling_tty_exact_phrase.v1')
            OR (@gafe19cd7_new_command_origin='local.http' AND @gafe19cd7_new_presenter_session_id IS NOT NULL
                AND @gafe19cd7_new_presenter_id='agent.run.presenter.local_web_shell.v1'
                AND @gafe19cd7_new_approval_method='agent.run.approval.local_web_shell_explicit_action.v1')
            OR (@gafe19cd7_new_command_origin='remote.channel' AND @gafe19cd7_new_presenter_session_id IS NOT NULL
                AND @gafe19cd7_new_presenter_id='agent.run.presenter.remote_channel.v1'
                AND @gafe19cd7_new_approval_method='exact_remote_channel_control'))
        AND ((@gafe19cd7_new_memory_mode='disabled' AND @gafe19cd7_new_memory_plugin_id IS NULL AND @gafe19cd7_new_memory_recall_provider_id IS NULL
                AND @gafe19cd7_new_memory_observe_provider_id IS NULL AND @gafe19cd7_new_memory_scope_id IS NULL)
            OR (@gafe19cd7_new_memory_mode='bound' AND @gafe19cd7_new_memory_plugin_id IS NOT NULL AND @gafe19cd7_new_memory_recall_provider_id IS NOT NULL
                AND @gafe19cd7_new_memory_observe_provider_id IS NOT NULL AND @gafe19cd7_new_memory_scope_id IS NOT NULL))
        AND @gafe19cd7_new_command_name='kernel.agent_runs.invoke'
        AND @gafe19cd7_new_request_schema_id<>'agent.run.contextual.request.v1'
        AND REGEXP_LIKE(@gafe19cd7_new_presenter_nonce,'^[A-Za-z0-9_-]{43}$','c')
        AND REGEXP_LIKE(@gafe19cd7_new_plan_commitment,'^hmac-sha256:[0-9a-f]{64}$','c')
        AND @gafe19cd7_new_fingerprint=SUBSTRING(@gafe19cd7_new_plan_commitment,13,16)
        AND (@gafe19cd7_new_invalidation_code IS NULL OR @gafe19cd7_new_invalidation_code IN ('expired','generation_changed',
            'agent_binding_changed','computer_binding_changed','policy_changed','limits_changed','predicate_changed',
            'presenter_denied','replaced','memory_owner_unavailable','response_construction_changed'))
        AND @gafe19cd7_new_state IN ('prepared','approved','consumed','expired','invalidated')
        AND @gafe19cd7_new_predicate_count BETWEEN 1 AND 16 AND @gafe19cd7_new_concurrency=1
        AND @gafe19cd7_new_computer_allowance BETWEEN 1 AND 9007199254740991
        AND @gafe19cd7_new_delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991
        AND @gafe19cd7_new_state_changed_at>=@gafe19cd7_new_issued_at AND @gafe19cd7_new_issued_at<@gafe19cd7_new_expires_at;
    IF @gafe19cd7_valid<>1 BEGIN THROW 50019,'Run challenge projection is inconsistent',1; END;
    IF @gafe19cd7_new_response_construction_json IS NOT NULL
        AND DATALENGTH(CONVERT(varchar(max),@gafe19cd7_new_response_construction_json COLLATE Latin1_General_100_BIN2_UTF8)) NOT BETWEEN 2 AND 262144 BEGIN
        THROW 50019,'Run challenge display exceeds its contract',1;
    END;
    SELECT @gafe19cd7_valid=COUNT(*) WHERE
        (@gafe19cd7_new_state='prepared' AND @gafe19cd7_new_state_changed_at=@gafe19cd7_new_issued_at AND @gafe19cd7_new_approved_at IS NULL AND @gafe19cd7_new_consumed_at IS NULL
            AND @gafe19cd7_new_job_id IS NULL AND @gafe19cd7_new_run_id IS NULL AND @gafe19cd7_new_delegation_id IS NULL AND @gafe19cd7_new_invalidation_code IS NULL)
        OR (@gafe19cd7_new_state='approved' AND @gafe19cd7_new_approved_at=@gafe19cd7_new_state_changed_at AND @gafe19cd7_new_approved_at<@gafe19cd7_new_expires_at
            AND @gafe19cd7_new_consumed_at IS NULL AND @gafe19cd7_new_job_id IS NULL AND @gafe19cd7_new_run_id IS NULL
            AND @gafe19cd7_new_delegation_id IS NULL AND @gafe19cd7_new_invalidation_code IS NULL)
        OR (@gafe19cd7_new_state='consumed' AND @gafe19cd7_new_consumed_at=@gafe19cd7_new_state_changed_at AND @gafe19cd7_new_approved_at<=@gafe19cd7_new_consumed_at
            AND @gafe19cd7_new_consumed_at<@gafe19cd7_new_expires_at AND @gafe19cd7_new_job_id IS NOT NULL AND @gafe19cd7_new_run_id IS NOT NULL
            AND @gafe19cd7_new_delegation_id IS NOT NULL AND @gafe19cd7_new_invalidation_code IS NULL)
        OR (@gafe19cd7_new_state='expired' AND @gafe19cd7_new_state_changed_at>=@gafe19cd7_new_expires_at AND @gafe19cd7_new_consumed_at IS NULL
            AND @gafe19cd7_new_job_id IS NULL AND @gafe19cd7_new_run_id IS NULL AND @gafe19cd7_new_delegation_id IS NULL
            AND @gafe19cd7_new_invalidation_code='expired' AND (@gafe19cd7_new_approved_at IS NULL OR @gafe19cd7_new_approved_at<=@gafe19cd7_new_state_changed_at))
        OR (@gafe19cd7_new_state='invalidated' AND @gafe19cd7_new_consumed_at IS NULL AND @gafe19cd7_new_job_id IS NULL AND @gafe19cd7_new_run_id IS NULL
            AND @gafe19cd7_new_delegation_id IS NULL AND @gafe19cd7_new_invalidation_code IS NOT NULL AND @gafe19cd7_new_invalidation_code<>'expired'
            AND @gafe19cd7_new_state_changed_at<@gafe19cd7_new_expires_at AND (@gafe19cd7_new_approved_at IS NULL OR @gafe19cd7_new_approved_at<=@gafe19cd7_new_state_changed_at)
            AND (@gafe19cd7_new_invalidation_code<>'memory_owner_unavailable' OR @gafe19cd7_new_memory_mode='bound'));
    IF @gafe19cd7_valid<>1 BEGIN THROW 50019,'Run challenge state is inconsistent',1; END;
 gafe19cd7_continue:
 FETCH NEXT FROM gafe19cd7_rows INTO @gafe19cd7_new_actor_id,@gafe19cd7_new_approval_method,@gafe19cd7_new_approved_at,@gafe19cd7_new_command_name,@gafe19cd7_new_command_origin,@gafe19cd7_new_computer_allowance,@gafe19cd7_new_concurrency,@gafe19cd7_new_consumed_at,@gafe19cd7_new_delegation_id,@gafe19cd7_new_delegation_lifetime_seconds,@gafe19cd7_new_expires_at,@gafe19cd7_new_fingerprint,@gafe19cd7_new_host_generation_id,@gafe19cd7_new_invalidation_code,@gafe19cd7_new_issued_at,@gafe19cd7_new_job_id,@gafe19cd7_new_memory_mode,@gafe19cd7_new_memory_observe_provider_id,@gafe19cd7_new_memory_plugin_id,@gafe19cd7_new_memory_recall_provider_id,@gafe19cd7_new_memory_scope_id,@gafe19cd7_new_plan_commitment,@gafe19cd7_new_predicate_count,@gafe19cd7_new_presenter_id,@gafe19cd7_new_presenter_nonce,@gafe19cd7_new_presenter_session_id,@gafe19cd7_new_remote_channel_json,@gafe19cd7_new_request_schema_id,@gafe19cd7_new_response_construction_display_digest,@gafe19cd7_new_response_construction_json,@gafe19cd7_new_run_id,@gafe19cd7_new_schema_id,@gafe19cd7_new_schema_version,@gafe19cd7_new_state,@gafe19cd7_new_state_changed_at,@gafe19cd7_new_warning_id;
 END;
 CLOSE gafe19cd7_rows;
 DEALLOCATE gafe19cd7_rows;
-- sequential_challenge_transition
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[challenge_id])=CONVERT(varbinary(max),d.[challenge_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @gfcbacfaf_new_actor_id nvarchar(256);
 DECLARE @gfcbacfaf_new_agent_binding_digest nvarchar(71);
 DECLARE @gfcbacfaf_new_agent_provider_id nvarchar(max);
 DECLARE @gfcbacfaf_new_agent_provider_plugin_id nvarchar(max);
 DECLARE @gfcbacfaf_new_agent_runtime_artifact_revision nvarchar(71);
 DECLARE @gfcbacfaf_new_approval_method nvarchar(256);
 DECLARE @gfcbacfaf_new_approved_at nvarchar(24);
 DECLARE @gfcbacfaf_new_authority_scope nvarchar(max);
 DECLARE @gfcbacfaf_new_challenge_id nvarchar(36);
 DECLARE @gfcbacfaf_new_command_name nvarchar(256);
 DECLARE @gfcbacfaf_new_command_origin nvarchar(256);
 DECLARE @gfcbacfaf_new_computer_allowance BIGINT;
 DECLARE @gfcbacfaf_new_computer_binding_digest nvarchar(71);
 DECLARE @gfcbacfaf_new_computer_output_flow_id nvarchar(256);
 DECLARE @gfcbacfaf_new_concurrency BIGINT;
 DECLARE @gfcbacfaf_new_consumed_at nvarchar(24);
 DECLARE @gfcbacfaf_new_delegation_id nvarchar(36);
 DECLARE @gfcbacfaf_new_delegation_lifetime_seconds BIGINT;
 DECLARE @gfcbacfaf_new_execution_profile nvarchar(256);
 DECLARE @gfcbacfaf_new_expires_at nvarchar(24);
 DECLARE @gfcbacfaf_new_fingerprint nvarchar(16);
 DECLARE @gfcbacfaf_new_host_generation_id nvarchar(36);
 DECLARE @gfcbacfaf_new_invocation_id nvarchar(36);
 DECLARE @gfcbacfaf_new_issued_at nvarchar(24);
 DECLARE @gfcbacfaf_new_job_id nvarchar(36);
 DECLARE @gfcbacfaf_new_limits_digest nvarchar(71);
 DECLARE @gfcbacfaf_new_memory_mode nvarchar(256);
 DECLARE @gfcbacfaf_new_memory_observe_provider_id nvarchar(max);
 DECLARE @gfcbacfaf_new_memory_plugin_id nvarchar(max);
 DECLARE @gfcbacfaf_new_memory_recall_provider_id nvarchar(max);
 DECLARE @gfcbacfaf_new_memory_scope_id nvarchar(max);
 DECLARE @gfcbacfaf_new_model_data_egress_class nvarchar(256);
 DECLARE @gfcbacfaf_new_model_id nvarchar(max);
 DECLARE @gfcbacfaf_new_model_provider_class nvarchar(256);
 DECLARE @gfcbacfaf_new_model_provider_id nvarchar(max);
 DECLARE @gfcbacfaf_new_model_provider_plugin_id nvarchar(max);
 DECLARE @gfcbacfaf_new_physical_resource_lock_id nvarchar(71);
 DECLARE @gfcbacfaf_new_plan_commitment nvarchar(76);
 DECLARE @gfcbacfaf_new_policy_digest nvarchar(71);
 DECLARE @gfcbacfaf_new_predicate_count BIGINT;
 DECLARE @gfcbacfaf_new_presenter_id nvarchar(256);
 DECLARE @gfcbacfaf_new_presenter_nonce nvarchar(43);
 DECLARE @gfcbacfaf_new_presenter_session_id nvarchar(36);
 DECLARE @gfcbacfaf_new_principal_class nvarchar(256);
 DECLARE @gfcbacfaf_new_remote_channel_json nvarchar(max);
 DECLARE @gfcbacfaf_new_request_schema_id nvarchar(256);
 DECLARE @gfcbacfaf_new_resource_descriptor_digest nvarchar(71);
 DECLARE @gfcbacfaf_new_resource_reference nvarchar(36);
 DECLARE @gfcbacfaf_new_response_construction_display_digest nvarchar(71);
 DECLARE @gfcbacfaf_new_response_construction_json nvarchar(max);
 DECLARE @gfcbacfaf_new_run_id nvarchar(36);
 DECLARE @gfcbacfaf_new_schema_id nvarchar(256);
 DECLARE @gfcbacfaf_new_schema_version BIGINT;
 DECLARE @gfcbacfaf_new_state nvarchar(256);
 DECLARE @gfcbacfaf_new_state_changed_at nvarchar(24);
 DECLARE @gfcbacfaf_new_warning_id nvarchar(256);
 DECLARE @gfcbacfaf_old_actor_id nvarchar(256);
 DECLARE @gfcbacfaf_old_agent_binding_digest nvarchar(71);
 DECLARE @gfcbacfaf_old_agent_provider_id nvarchar(max);
 DECLARE @gfcbacfaf_old_agent_provider_plugin_id nvarchar(max);
 DECLARE @gfcbacfaf_old_agent_runtime_artifact_revision nvarchar(71);
 DECLARE @gfcbacfaf_old_approval_method nvarchar(256);
 DECLARE @gfcbacfaf_old_authority_scope nvarchar(max);
 DECLARE @gfcbacfaf_old_challenge_id nvarchar(36);
 DECLARE @gfcbacfaf_old_command_name nvarchar(256);
 DECLARE @gfcbacfaf_old_command_origin nvarchar(256);
 DECLARE @gfcbacfaf_old_computer_allowance BIGINT;
 DECLARE @gfcbacfaf_old_computer_binding_digest nvarchar(71);
 DECLARE @gfcbacfaf_old_computer_output_flow_id nvarchar(256);
 DECLARE @gfcbacfaf_old_concurrency BIGINT;
 DECLARE @gfcbacfaf_old_delegation_lifetime_seconds BIGINT;
 DECLARE @gfcbacfaf_old_execution_profile nvarchar(256);
 DECLARE @gfcbacfaf_old_expires_at nvarchar(24);
 DECLARE @gfcbacfaf_old_fingerprint nvarchar(16);
 DECLARE @gfcbacfaf_old_host_generation_id nvarchar(36);
 DECLARE @gfcbacfaf_old_invocation_id nvarchar(36);
 DECLARE @gfcbacfaf_old_issued_at nvarchar(24);
 DECLARE @gfcbacfaf_old_limits_digest nvarchar(71);
 DECLARE @gfcbacfaf_old_memory_mode nvarchar(256);
 DECLARE @gfcbacfaf_old_memory_observe_provider_id nvarchar(max);
 DECLARE @gfcbacfaf_old_memory_plugin_id nvarchar(max);
 DECLARE @gfcbacfaf_old_memory_recall_provider_id nvarchar(max);
 DECLARE @gfcbacfaf_old_memory_scope_id nvarchar(max);
 DECLARE @gfcbacfaf_old_model_data_egress_class nvarchar(256);
 DECLARE @gfcbacfaf_old_model_id nvarchar(max);
 DECLARE @gfcbacfaf_old_model_provider_class nvarchar(256);
 DECLARE @gfcbacfaf_old_model_provider_id nvarchar(max);
 DECLARE @gfcbacfaf_old_model_provider_plugin_id nvarchar(max);
 DECLARE @gfcbacfaf_old_physical_resource_lock_id nvarchar(71);
 DECLARE @gfcbacfaf_old_plan_commitment nvarchar(76);
 DECLARE @gfcbacfaf_old_policy_digest nvarchar(71);
 DECLARE @gfcbacfaf_old_predicate_count BIGINT;
 DECLARE @gfcbacfaf_old_presenter_id nvarchar(256);
 DECLARE @gfcbacfaf_old_presenter_nonce nvarchar(43);
 DECLARE @gfcbacfaf_old_presenter_session_id nvarchar(36);
 DECLARE @gfcbacfaf_old_principal_class nvarchar(256);
 DECLARE @gfcbacfaf_old_remote_channel_json nvarchar(max);
 DECLARE @gfcbacfaf_old_request_schema_id nvarchar(256);
 DECLARE @gfcbacfaf_old_resource_descriptor_digest nvarchar(71);
 DECLARE @gfcbacfaf_old_resource_reference nvarchar(36);
 DECLARE @gfcbacfaf_old_response_construction_display_digest nvarchar(71);
 DECLARE @gfcbacfaf_old_response_construction_json nvarchar(max);
 DECLARE @gfcbacfaf_old_schema_id nvarchar(256);
 DECLARE @gfcbacfaf_old_schema_version BIGINT;
 DECLARE @gfcbacfaf_old_state nvarchar(256);
 DECLARE @gfcbacfaf_old_state_changed_at nvarchar(24);
 DECLARE @gfcbacfaf_old_warning_id nvarchar(256);
 DECLARE @gfcbacfaf_present BIGINT;
 DECLARE gfcbacfaf_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[actor_id],i.[agent_binding_digest],i.[agent_provider_id],i.[agent_provider_plugin_id],i.[agent_runtime_artifact_revision],i.[approval_method],i.[approved_at],i.[authority_scope],i.[challenge_id],i.[command_name],i.[command_origin],i.[computer_allowance],i.[computer_binding_digest],i.[computer_output_flow_id],i.[concurrency],i.[consumed_at],i.[delegation_id],i.[delegation_lifetime_seconds],i.[execution_profile],i.[expires_at],i.[fingerprint],i.[host_generation_id],i.[invocation_id],i.[issued_at],i.[job_id],i.[limits_digest],i.[memory_mode],i.[memory_observe_provider_id],i.[memory_plugin_id],i.[memory_recall_provider_id],i.[memory_scope_id],i.[model_data_egress_class],i.[model_id],i.[model_provider_class],i.[model_provider_id],i.[model_provider_plugin_id],i.[physical_resource_lock_id],i.[plan_commitment],i.[policy_digest],i.[predicate_count],i.[presenter_id],i.[presenter_nonce],i.[presenter_session_id],i.[principal_class],i.[remote_channel_json],i.[request_schema_id],i.[resource_descriptor_digest],i.[resource_reference],i.[response_construction_display_digest],i.[response_construction_json],i.[run_id],i.[schema_id],i.[schema_version],i.[state],i.[state_changed_at],i.[warning_id],d.[actor_id],d.[agent_binding_digest],d.[agent_provider_id],d.[agent_provider_plugin_id],d.[agent_runtime_artifact_revision],d.[approval_method],d.[authority_scope],d.[challenge_id],d.[command_name],d.[command_origin],d.[computer_allowance],d.[computer_binding_digest],d.[computer_output_flow_id],d.[concurrency],d.[delegation_lifetime_seconds],d.[execution_profile],d.[expires_at],d.[fingerprint],d.[host_generation_id],d.[invocation_id],d.[issued_at],d.[limits_digest],d.[memory_mode],d.[memory_observe_provider_id],d.[memory_plugin_id],d.[memory_recall_provider_id],d.[memory_scope_id],d.[model_data_egress_class],d.[model_id],d.[model_provider_class],d.[model_provider_id],d.[model_provider_plugin_id],d.[physical_resource_lock_id],d.[plan_commitment],d.[policy_digest],d.[predicate_count],d.[presenter_id],d.[presenter_nonce],d.[presenter_session_id],d.[principal_class],d.[remote_channel_json],d.[request_schema_id],d.[resource_descriptor_digest],d.[resource_reference],d.[response_construction_display_digest],d.[response_construction_json],d.[schema_id],d.[schema_version],d.[state],d.[state_changed_at],d.[warning_id] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[challenge_id])=CONVERT(varbinary(max),d.[challenge_id]);
 OPEN gfcbacfaf_rows;
 FETCH NEXT FROM gfcbacfaf_rows INTO @gfcbacfaf_new_actor_id,@gfcbacfaf_new_agent_binding_digest,@gfcbacfaf_new_agent_provider_id,@gfcbacfaf_new_agent_provider_plugin_id,@gfcbacfaf_new_agent_runtime_artifact_revision,@gfcbacfaf_new_approval_method,@gfcbacfaf_new_approved_at,@gfcbacfaf_new_authority_scope,@gfcbacfaf_new_challenge_id,@gfcbacfaf_new_command_name,@gfcbacfaf_new_command_origin,@gfcbacfaf_new_computer_allowance,@gfcbacfaf_new_computer_binding_digest,@gfcbacfaf_new_computer_output_flow_id,@gfcbacfaf_new_concurrency,@gfcbacfaf_new_consumed_at,@gfcbacfaf_new_delegation_id,@gfcbacfaf_new_delegation_lifetime_seconds,@gfcbacfaf_new_execution_profile,@gfcbacfaf_new_expires_at,@gfcbacfaf_new_fingerprint,@gfcbacfaf_new_host_generation_id,@gfcbacfaf_new_invocation_id,@gfcbacfaf_new_issued_at,@gfcbacfaf_new_job_id,@gfcbacfaf_new_limits_digest,@gfcbacfaf_new_memory_mode,@gfcbacfaf_new_memory_observe_provider_id,@gfcbacfaf_new_memory_plugin_id,@gfcbacfaf_new_memory_recall_provider_id,@gfcbacfaf_new_memory_scope_id,@gfcbacfaf_new_model_data_egress_class,@gfcbacfaf_new_model_id,@gfcbacfaf_new_model_provider_class,@gfcbacfaf_new_model_provider_id,@gfcbacfaf_new_model_provider_plugin_id,@gfcbacfaf_new_physical_resource_lock_id,@gfcbacfaf_new_plan_commitment,@gfcbacfaf_new_policy_digest,@gfcbacfaf_new_predicate_count,@gfcbacfaf_new_presenter_id,@gfcbacfaf_new_presenter_nonce,@gfcbacfaf_new_presenter_session_id,@gfcbacfaf_new_principal_class,@gfcbacfaf_new_remote_channel_json,@gfcbacfaf_new_request_schema_id,@gfcbacfaf_new_resource_descriptor_digest,@gfcbacfaf_new_resource_reference,@gfcbacfaf_new_response_construction_display_digest,@gfcbacfaf_new_response_construction_json,@gfcbacfaf_new_run_id,@gfcbacfaf_new_schema_id,@gfcbacfaf_new_schema_version,@gfcbacfaf_new_state,@gfcbacfaf_new_state_changed_at,@gfcbacfaf_new_warning_id,@gfcbacfaf_old_actor_id,@gfcbacfaf_old_agent_binding_digest,@gfcbacfaf_old_agent_provider_id,@gfcbacfaf_old_agent_provider_plugin_id,@gfcbacfaf_old_agent_runtime_artifact_revision,@gfcbacfaf_old_approval_method,@gfcbacfaf_old_authority_scope,@gfcbacfaf_old_challenge_id,@gfcbacfaf_old_command_name,@gfcbacfaf_old_command_origin,@gfcbacfaf_old_computer_allowance,@gfcbacfaf_old_computer_binding_digest,@gfcbacfaf_old_computer_output_flow_id,@gfcbacfaf_old_concurrency,@gfcbacfaf_old_delegation_lifetime_seconds,@gfcbacfaf_old_execution_profile,@gfcbacfaf_old_expires_at,@gfcbacfaf_old_fingerprint,@gfcbacfaf_old_host_generation_id,@gfcbacfaf_old_invocation_id,@gfcbacfaf_old_issued_at,@gfcbacfaf_old_limits_digest,@gfcbacfaf_old_memory_mode,@gfcbacfaf_old_memory_observe_provider_id,@gfcbacfaf_old_memory_plugin_id,@gfcbacfaf_old_memory_recall_provider_id,@gfcbacfaf_old_memory_scope_id,@gfcbacfaf_old_model_data_egress_class,@gfcbacfaf_old_model_id,@gfcbacfaf_old_model_provider_class,@gfcbacfaf_old_model_provider_id,@gfcbacfaf_old_model_provider_plugin_id,@gfcbacfaf_old_physical_resource_lock_id,@gfcbacfaf_old_plan_commitment,@gfcbacfaf_old_policy_digest,@gfcbacfaf_old_predicate_count,@gfcbacfaf_old_presenter_id,@gfcbacfaf_old_presenter_nonce,@gfcbacfaf_old_presenter_session_id,@gfcbacfaf_old_principal_class,@gfcbacfaf_old_remote_channel_json,@gfcbacfaf_old_request_schema_id,@gfcbacfaf_old_resource_descriptor_digest,@gfcbacfaf_old_resource_reference,@gfcbacfaf_old_response_construction_display_digest,@gfcbacfaf_old_response_construction_json,@gfcbacfaf_old_schema_id,@gfcbacfaf_old_schema_version,@gfcbacfaf_old_state,@gfcbacfaf_old_state_changed_at,@gfcbacfaf_old_warning_id;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF (@gfcbacfaf_new_schema_id<>@gfcbacfaf_old_schema_id OR (@gfcbacfaf_new_schema_id IS NULL AND @gfcbacfaf_old_schema_id IS NOT NULL)
            OR (@gfcbacfaf_new_schema_id IS NOT NULL AND @gfcbacfaf_old_schema_id IS NULL))
        OR (@gfcbacfaf_new_schema_version<>@gfcbacfaf_old_schema_version OR (@gfcbacfaf_new_schema_version IS NULL AND @gfcbacfaf_old_schema_version IS NOT NULL)
            OR (@gfcbacfaf_new_schema_version IS NOT NULL AND @gfcbacfaf_old_schema_version IS NULL))
        OR (@gfcbacfaf_new_challenge_id<>@gfcbacfaf_old_challenge_id OR (@gfcbacfaf_new_challenge_id IS NULL AND @gfcbacfaf_old_challenge_id IS NOT NULL)
            OR (@gfcbacfaf_new_challenge_id IS NOT NULL AND @gfcbacfaf_old_challenge_id IS NULL))
        OR (@gfcbacfaf_new_invocation_id<>@gfcbacfaf_old_invocation_id OR (@gfcbacfaf_new_invocation_id IS NULL AND @gfcbacfaf_old_invocation_id IS NOT NULL)
            OR (@gfcbacfaf_new_invocation_id IS NOT NULL AND @gfcbacfaf_old_invocation_id IS NULL))
        OR (@gfcbacfaf_new_execution_profile<>@gfcbacfaf_old_execution_profile OR (@gfcbacfaf_new_execution_profile IS NULL AND @gfcbacfaf_old_execution_profile IS NOT NULL)
            OR (@gfcbacfaf_new_execution_profile IS NOT NULL AND @gfcbacfaf_old_execution_profile IS NULL))
        OR (@gfcbacfaf_new_actor_id<>@gfcbacfaf_old_actor_id OR (@gfcbacfaf_new_actor_id IS NULL AND @gfcbacfaf_old_actor_id IS NOT NULL)
            OR (@gfcbacfaf_new_actor_id IS NOT NULL AND @gfcbacfaf_old_actor_id IS NULL))
        OR (@gfcbacfaf_new_command_name<>@gfcbacfaf_old_command_name OR (@gfcbacfaf_new_command_name IS NULL AND @gfcbacfaf_old_command_name IS NOT NULL)
            OR (@gfcbacfaf_new_command_name IS NOT NULL AND @gfcbacfaf_old_command_name IS NULL))
        OR (@gfcbacfaf_new_command_origin<>@gfcbacfaf_old_command_origin OR (@gfcbacfaf_new_command_origin IS NULL AND @gfcbacfaf_old_command_origin IS NOT NULL)
            OR (@gfcbacfaf_new_command_origin IS NOT NULL AND @gfcbacfaf_old_command_origin IS NULL))
        OR ((CASE WHEN CONVERT(varbinary(max),@gfcbacfaf_new_authority_scope)=CONVERT(varbinary(max),@gfcbacfaf_old_authority_scope) THEN 0 WHEN @gfcbacfaf_new_authority_scope IS NULL OR @gfcbacfaf_old_authority_scope IS NULL THEN NULL ELSE 1 END)<>0 OR (@gfcbacfaf_new_authority_scope IS NULL AND @gfcbacfaf_old_authority_scope IS NOT NULL)
            OR (@gfcbacfaf_new_authority_scope IS NOT NULL AND @gfcbacfaf_old_authority_scope IS NULL))
        OR (@gfcbacfaf_new_presenter_id<>@gfcbacfaf_old_presenter_id OR (@gfcbacfaf_new_presenter_id IS NULL AND @gfcbacfaf_old_presenter_id IS NOT NULL)
            OR (@gfcbacfaf_new_presenter_id IS NOT NULL AND @gfcbacfaf_old_presenter_id IS NULL))
        OR (@gfcbacfaf_new_approval_method<>@gfcbacfaf_old_approval_method OR (@gfcbacfaf_new_approval_method IS NULL AND @gfcbacfaf_old_approval_method IS NOT NULL)
            OR (@gfcbacfaf_new_approval_method IS NOT NULL AND @gfcbacfaf_old_approval_method IS NULL))
        OR (@gfcbacfaf_new_warning_id<>@gfcbacfaf_old_warning_id OR (@gfcbacfaf_new_warning_id IS NULL AND @gfcbacfaf_old_warning_id IS NOT NULL)
            OR (@gfcbacfaf_new_warning_id IS NOT NULL AND @gfcbacfaf_old_warning_id IS NULL))
        OR (@gfcbacfaf_new_presenter_nonce<>@gfcbacfaf_old_presenter_nonce OR (@gfcbacfaf_new_presenter_nonce IS NULL AND @gfcbacfaf_old_presenter_nonce IS NOT NULL)
            OR (@gfcbacfaf_new_presenter_nonce IS NOT NULL AND @gfcbacfaf_old_presenter_nonce IS NULL))
        OR (@gfcbacfaf_new_presenter_session_id<>@gfcbacfaf_old_presenter_session_id OR (@gfcbacfaf_new_presenter_session_id IS NULL AND @gfcbacfaf_old_presenter_session_id IS NOT NULL)
            OR (@gfcbacfaf_new_presenter_session_id IS NOT NULL AND @gfcbacfaf_old_presenter_session_id IS NULL))
        OR (@gfcbacfaf_new_host_generation_id<>@gfcbacfaf_old_host_generation_id OR (@gfcbacfaf_new_host_generation_id IS NULL AND @gfcbacfaf_old_host_generation_id IS NOT NULL)
            OR (@gfcbacfaf_new_host_generation_id IS NOT NULL AND @gfcbacfaf_old_host_generation_id IS NULL))
        OR ((CASE WHEN CONVERT(varbinary(max),@gfcbacfaf_new_agent_provider_id)=CONVERT(varbinary(max),@gfcbacfaf_old_agent_provider_id) THEN 0 WHEN @gfcbacfaf_new_agent_provider_id IS NULL OR @gfcbacfaf_old_agent_provider_id IS NULL THEN NULL ELSE 1 END)<>0 OR (@gfcbacfaf_new_agent_provider_id IS NULL AND @gfcbacfaf_old_agent_provider_id IS NOT NULL)
            OR (@gfcbacfaf_new_agent_provider_id IS NOT NULL AND @gfcbacfaf_old_agent_provider_id IS NULL))
        OR ((CASE WHEN CONVERT(varbinary(max),@gfcbacfaf_new_agent_provider_plugin_id)=CONVERT(varbinary(max),@gfcbacfaf_old_agent_provider_plugin_id) THEN 0 WHEN @gfcbacfaf_new_agent_provider_plugin_id IS NULL OR @gfcbacfaf_old_agent_provider_plugin_id IS NULL THEN NULL ELSE 1 END)<>0 OR (@gfcbacfaf_new_agent_provider_plugin_id IS NULL AND @gfcbacfaf_old_agent_provider_plugin_id IS NOT NULL)
            OR (@gfcbacfaf_new_agent_provider_plugin_id IS NOT NULL AND @gfcbacfaf_old_agent_provider_plugin_id IS NULL))
        OR (@gfcbacfaf_new_agent_runtime_artifact_revision<>@gfcbacfaf_old_agent_runtime_artifact_revision OR (@gfcbacfaf_new_agent_runtime_artifact_revision IS NULL AND @gfcbacfaf_old_agent_runtime_artifact_revision IS NOT NULL)
            OR (@gfcbacfaf_new_agent_runtime_artifact_revision IS NOT NULL AND @gfcbacfaf_old_agent_runtime_artifact_revision IS NULL))
        OR ((CASE WHEN CONVERT(varbinary(max),@gfcbacfaf_new_model_provider_id)=CONVERT(varbinary(max),@gfcbacfaf_old_model_provider_id) THEN 0 WHEN @gfcbacfaf_new_model_provider_id IS NULL OR @gfcbacfaf_old_model_provider_id IS NULL THEN NULL ELSE 1 END)<>0 OR (@gfcbacfaf_new_model_provider_id IS NULL AND @gfcbacfaf_old_model_provider_id IS NOT NULL)
            OR (@gfcbacfaf_new_model_provider_id IS NOT NULL AND @gfcbacfaf_old_model_provider_id IS NULL))
        OR ((CASE WHEN CONVERT(varbinary(max),@gfcbacfaf_new_model_provider_plugin_id)=CONVERT(varbinary(max),@gfcbacfaf_old_model_provider_plugin_id) THEN 0 WHEN @gfcbacfaf_new_model_provider_plugin_id IS NULL OR @gfcbacfaf_old_model_provider_plugin_id IS NULL THEN NULL ELSE 1 END)<>0 OR (@gfcbacfaf_new_model_provider_plugin_id IS NULL AND @gfcbacfaf_old_model_provider_plugin_id IS NOT NULL)
            OR (@gfcbacfaf_new_model_provider_plugin_id IS NOT NULL AND @gfcbacfaf_old_model_provider_plugin_id IS NULL))
        OR ((CASE WHEN CONVERT(varbinary(max),@gfcbacfaf_new_model_id)=CONVERT(varbinary(max),@gfcbacfaf_old_model_id) THEN 0 WHEN @gfcbacfaf_new_model_id IS NULL OR @gfcbacfaf_old_model_id IS NULL THEN NULL ELSE 1 END)<>0 OR (@gfcbacfaf_new_model_id IS NULL AND @gfcbacfaf_old_model_id IS NOT NULL)
            OR (@gfcbacfaf_new_model_id IS NOT NULL AND @gfcbacfaf_old_model_id IS NULL))
        OR (@gfcbacfaf_new_model_provider_class<>@gfcbacfaf_old_model_provider_class OR (@gfcbacfaf_new_model_provider_class IS NULL AND @gfcbacfaf_old_model_provider_class IS NOT NULL)
            OR (@gfcbacfaf_new_model_provider_class IS NOT NULL AND @gfcbacfaf_old_model_provider_class IS NULL))
        OR (@gfcbacfaf_new_model_data_egress_class<>@gfcbacfaf_old_model_data_egress_class OR (@gfcbacfaf_new_model_data_egress_class IS NULL AND @gfcbacfaf_old_model_data_egress_class IS NOT NULL)
            OR (@gfcbacfaf_new_model_data_egress_class IS NOT NULL AND @gfcbacfaf_old_model_data_egress_class IS NULL))
        OR (@gfcbacfaf_new_memory_mode<>@gfcbacfaf_old_memory_mode OR (@gfcbacfaf_new_memory_mode IS NULL AND @gfcbacfaf_old_memory_mode IS NOT NULL)
            OR (@gfcbacfaf_new_memory_mode IS NOT NULL AND @gfcbacfaf_old_memory_mode IS NULL))
        OR ((CASE WHEN CONVERT(varbinary(max),@gfcbacfaf_new_memory_plugin_id)=CONVERT(varbinary(max),@gfcbacfaf_old_memory_plugin_id) THEN 0 WHEN @gfcbacfaf_new_memory_plugin_id IS NULL OR @gfcbacfaf_old_memory_plugin_id IS NULL THEN NULL ELSE 1 END)<>0 OR (@gfcbacfaf_new_memory_plugin_id IS NULL AND @gfcbacfaf_old_memory_plugin_id IS NOT NULL)
            OR (@gfcbacfaf_new_memory_plugin_id IS NOT NULL AND @gfcbacfaf_old_memory_plugin_id IS NULL))
        OR ((CASE WHEN CONVERT(varbinary(max),@gfcbacfaf_new_memory_recall_provider_id)=CONVERT(varbinary(max),@gfcbacfaf_old_memory_recall_provider_id) THEN 0 WHEN @gfcbacfaf_new_memory_recall_provider_id IS NULL OR @gfcbacfaf_old_memory_recall_provider_id IS NULL THEN NULL ELSE 1 END)<>0 OR (@gfcbacfaf_new_memory_recall_provider_id IS NULL AND @gfcbacfaf_old_memory_recall_provider_id IS NOT NULL)
            OR (@gfcbacfaf_new_memory_recall_provider_id IS NOT NULL AND @gfcbacfaf_old_memory_recall_provider_id IS NULL))
        OR ((CASE WHEN CONVERT(varbinary(max),@gfcbacfaf_new_memory_observe_provider_id)=CONVERT(varbinary(max),@gfcbacfaf_old_memory_observe_provider_id) THEN 0 WHEN @gfcbacfaf_new_memory_observe_provider_id IS NULL OR @gfcbacfaf_old_memory_observe_provider_id IS NULL THEN NULL ELSE 1 END)<>0 OR (@gfcbacfaf_new_memory_observe_provider_id IS NULL AND @gfcbacfaf_old_memory_observe_provider_id IS NOT NULL)
            OR (@gfcbacfaf_new_memory_observe_provider_id IS NOT NULL AND @gfcbacfaf_old_memory_observe_provider_id IS NULL))
        OR ((CASE WHEN CONVERT(varbinary(max),@gfcbacfaf_new_memory_scope_id)=CONVERT(varbinary(max),@gfcbacfaf_old_memory_scope_id) THEN 0 WHEN @gfcbacfaf_new_memory_scope_id IS NULL OR @gfcbacfaf_old_memory_scope_id IS NULL THEN NULL ELSE 1 END)<>0 OR (@gfcbacfaf_new_memory_scope_id IS NULL AND @gfcbacfaf_old_memory_scope_id IS NOT NULL)
            OR (@gfcbacfaf_new_memory_scope_id IS NOT NULL AND @gfcbacfaf_old_memory_scope_id IS NULL))
        OR (@gfcbacfaf_new_resource_reference<>@gfcbacfaf_old_resource_reference OR (@gfcbacfaf_new_resource_reference IS NULL AND @gfcbacfaf_old_resource_reference IS NOT NULL)
            OR (@gfcbacfaf_new_resource_reference IS NOT NULL AND @gfcbacfaf_old_resource_reference IS NULL))
        OR (@gfcbacfaf_new_resource_descriptor_digest<>@gfcbacfaf_old_resource_descriptor_digest OR (@gfcbacfaf_new_resource_descriptor_digest IS NULL AND @gfcbacfaf_old_resource_descriptor_digest IS NOT NULL)
            OR (@gfcbacfaf_new_resource_descriptor_digest IS NOT NULL AND @gfcbacfaf_old_resource_descriptor_digest IS NULL))
        OR (@gfcbacfaf_new_principal_class<>@gfcbacfaf_old_principal_class OR (@gfcbacfaf_new_principal_class IS NULL AND @gfcbacfaf_old_principal_class IS NOT NULL)
            OR (@gfcbacfaf_new_principal_class IS NOT NULL AND @gfcbacfaf_old_principal_class IS NULL))
        OR (@gfcbacfaf_new_agent_binding_digest<>@gfcbacfaf_old_agent_binding_digest OR (@gfcbacfaf_new_agent_binding_digest IS NULL AND @gfcbacfaf_old_agent_binding_digest IS NOT NULL)
            OR (@gfcbacfaf_new_agent_binding_digest IS NOT NULL AND @gfcbacfaf_old_agent_binding_digest IS NULL))
        OR (@gfcbacfaf_new_computer_binding_digest<>@gfcbacfaf_old_computer_binding_digest OR (@gfcbacfaf_new_computer_binding_digest IS NULL AND @gfcbacfaf_old_computer_binding_digest IS NOT NULL)
            OR (@gfcbacfaf_new_computer_binding_digest IS NOT NULL AND @gfcbacfaf_old_computer_binding_digest IS NULL))
        OR (@gfcbacfaf_new_physical_resource_lock_id<>@gfcbacfaf_old_physical_resource_lock_id OR (@gfcbacfaf_new_physical_resource_lock_id IS NULL AND @gfcbacfaf_old_physical_resource_lock_id IS NOT NULL)
            OR (@gfcbacfaf_new_physical_resource_lock_id IS NOT NULL AND @gfcbacfaf_old_physical_resource_lock_id IS NULL))
        OR (@gfcbacfaf_new_policy_digest<>@gfcbacfaf_old_policy_digest OR (@gfcbacfaf_new_policy_digest IS NULL AND @gfcbacfaf_old_policy_digest IS NOT NULL)
            OR (@gfcbacfaf_new_policy_digest IS NOT NULL AND @gfcbacfaf_old_policy_digest IS NULL))
        OR (@gfcbacfaf_new_limits_digest<>@gfcbacfaf_old_limits_digest OR (@gfcbacfaf_new_limits_digest IS NULL AND @gfcbacfaf_old_limits_digest IS NOT NULL)
            OR (@gfcbacfaf_new_limits_digest IS NOT NULL AND @gfcbacfaf_old_limits_digest IS NULL))
        OR (@gfcbacfaf_new_predicate_count<>@gfcbacfaf_old_predicate_count OR (@gfcbacfaf_new_predicate_count IS NULL AND @gfcbacfaf_old_predicate_count IS NOT NULL)
            OR (@gfcbacfaf_new_predicate_count IS NOT NULL AND @gfcbacfaf_old_predicate_count IS NULL))
        OR (@gfcbacfaf_new_computer_output_flow_id<>@gfcbacfaf_old_computer_output_flow_id OR (@gfcbacfaf_new_computer_output_flow_id IS NULL AND @gfcbacfaf_old_computer_output_flow_id IS NOT NULL)
            OR (@gfcbacfaf_new_computer_output_flow_id IS NOT NULL AND @gfcbacfaf_old_computer_output_flow_id IS NULL))
        OR (@gfcbacfaf_new_concurrency<>@gfcbacfaf_old_concurrency OR (@gfcbacfaf_new_concurrency IS NULL AND @gfcbacfaf_old_concurrency IS NOT NULL)
            OR (@gfcbacfaf_new_concurrency IS NOT NULL AND @gfcbacfaf_old_concurrency IS NULL))
        OR (@gfcbacfaf_new_plan_commitment<>@gfcbacfaf_old_plan_commitment OR (@gfcbacfaf_new_plan_commitment IS NULL AND @gfcbacfaf_old_plan_commitment IS NOT NULL)
            OR (@gfcbacfaf_new_plan_commitment IS NOT NULL AND @gfcbacfaf_old_plan_commitment IS NULL))
        OR (@gfcbacfaf_new_fingerprint<>@gfcbacfaf_old_fingerprint OR (@gfcbacfaf_new_fingerprint IS NULL AND @gfcbacfaf_old_fingerprint IS NOT NULL)
            OR (@gfcbacfaf_new_fingerprint IS NOT NULL AND @gfcbacfaf_old_fingerprint IS NULL))
        OR (@gfcbacfaf_new_request_schema_id<>@gfcbacfaf_old_request_schema_id OR (@gfcbacfaf_new_request_schema_id IS NULL AND @gfcbacfaf_old_request_schema_id IS NOT NULL)
            OR (@gfcbacfaf_new_request_schema_id IS NOT NULL AND @gfcbacfaf_old_request_schema_id IS NULL))
        OR (@gfcbacfaf_new_computer_allowance<>@gfcbacfaf_old_computer_allowance OR (@gfcbacfaf_new_computer_allowance IS NULL AND @gfcbacfaf_old_computer_allowance IS NOT NULL)
            OR (@gfcbacfaf_new_computer_allowance IS NOT NULL AND @gfcbacfaf_old_computer_allowance IS NULL))
        OR (@gfcbacfaf_new_delegation_lifetime_seconds<>@gfcbacfaf_old_delegation_lifetime_seconds OR (@gfcbacfaf_new_delegation_lifetime_seconds IS NULL AND @gfcbacfaf_old_delegation_lifetime_seconds IS NOT NULL)
            OR (@gfcbacfaf_new_delegation_lifetime_seconds IS NOT NULL AND @gfcbacfaf_old_delegation_lifetime_seconds IS NULL))
        OR (@gfcbacfaf_new_issued_at<>@gfcbacfaf_old_issued_at OR (@gfcbacfaf_new_issued_at IS NULL AND @gfcbacfaf_old_issued_at IS NOT NULL)
            OR (@gfcbacfaf_new_issued_at IS NOT NULL AND @gfcbacfaf_old_issued_at IS NULL))
        OR (@gfcbacfaf_new_expires_at<>@gfcbacfaf_old_expires_at OR (@gfcbacfaf_new_expires_at IS NULL AND @gfcbacfaf_old_expires_at IS NOT NULL)
            OR (@gfcbacfaf_new_expires_at IS NOT NULL AND @gfcbacfaf_old_expires_at IS NULL))
        OR ((CASE WHEN CONVERT(varbinary(max),@gfcbacfaf_new_response_construction_json)=CONVERT(varbinary(max),@gfcbacfaf_old_response_construction_json) THEN 0 WHEN @gfcbacfaf_new_response_construction_json IS NULL OR @gfcbacfaf_old_response_construction_json IS NULL THEN NULL ELSE 1 END)<>0 OR (@gfcbacfaf_new_response_construction_json IS NULL AND @gfcbacfaf_old_response_construction_json IS NOT NULL)
            OR (@gfcbacfaf_new_response_construction_json IS NOT NULL AND @gfcbacfaf_old_response_construction_json IS NULL))
        OR (@gfcbacfaf_new_response_construction_display_digest<>@gfcbacfaf_old_response_construction_display_digest OR (@gfcbacfaf_new_response_construction_display_digest IS NULL AND @gfcbacfaf_old_response_construction_display_digest IS NOT NULL)
            OR (@gfcbacfaf_new_response_construction_display_digest IS NOT NULL AND @gfcbacfaf_old_response_construction_display_digest IS NULL))
        OR ((CASE WHEN CONVERT(varbinary(max),@gfcbacfaf_new_remote_channel_json)=CONVERT(varbinary(max),@gfcbacfaf_old_remote_channel_json) THEN 0 WHEN @gfcbacfaf_new_remote_channel_json IS NULL OR @gfcbacfaf_old_remote_channel_json IS NULL THEN NULL ELSE 1 END)<>0 OR (@gfcbacfaf_new_remote_channel_json IS NULL AND @gfcbacfaf_old_remote_channel_json IS NOT NULL)
            OR (@gfcbacfaf_new_remote_channel_json IS NOT NULL AND @gfcbacfaf_old_remote_channel_json IS NULL))
        OR @gfcbacfaf_old_state IN ('consumed','expired','invalidated') OR @gfcbacfaf_new_state_changed_at<@gfcbacfaf_old_state_changed_at
        OR (@gfcbacfaf_old_state='prepared' AND @gfcbacfaf_new_state NOT IN ('approved','expired','invalidated'))
        OR (@gfcbacfaf_old_state='approved' AND @gfcbacfaf_new_state NOT IN ('consumed','expired','invalidated')) BEGIN
        THROW 50020,'Run challenge transition is incoherent',1;
    END;
    IF @gfcbacfaf_new_state='consumed' BEGIN
        SELECT @gfcbacfaf_present=COUNT(*) FROM agent_run_sequential_delegations d
        JOIN jobs j ON j.id=d.job_id JOIN runs r ON r.id=d.run_id
        WHERE d.delegation_id=@gfcbacfaf_new_delegation_id AND d.challenge_id=@gfcbacfaf_new_challenge_id AND d.invocation_id=@gfcbacfaf_new_invocation_id
            AND d.job_id=@gfcbacfaf_new_job_id AND d.run_id=@gfcbacfaf_new_run_id AND j.state='running' AND r.state='running'
            AND (CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'actor_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'actor_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gfcbacfaf_new_actor_id
            AND (([__core__].core_json_fragment(d.delegation_scope_json,N'$',N'remote_channel') IS NULL
                    AND @gfcbacfaf_new_remote_channel_json IS NULL)
                OR ([__core__].core_json_equal([__core__].core_json_fragment(d.delegation_scope_json,N'$',N'remote_channel'),@gfcbacfaf_new_remote_channel_json)=1))
            AND (CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'command_origin') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'command_origin',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gfcbacfaf_new_command_origin
            AND (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'authority_scope') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'authority_scope',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@gfcbacfaf_new_authority_scope) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'authority_scope') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'authority_scope',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @gfcbacfaf_new_authority_scope IS NULL THEN NULL ELSE 1 END)=0
            AND (CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'agent_binding_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'agent_binding_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gfcbacfaf_new_agent_binding_digest
            AND (CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'computer_binding_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'computer_binding_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gfcbacfaf_new_computer_binding_digest
            AND (CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'physical_resource_lock_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'physical_resource_lock_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gfcbacfaf_new_physical_resource_lock_id
            AND (CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'policy_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'policy_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gfcbacfaf_new_policy_digest
            AND (CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'limits_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'limits_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gfcbacfaf_new_limits_digest
            AND (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'predicate_count',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)))=@gfcbacfaf_new_predicate_count
            AND (CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'plan_commitment') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'plan_commitment',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gfcbacfaf_new_plan_commitment
            AND (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'allowance_total',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)))=@gfcbacfaf_new_computer_allowance
            AND (CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'issued_at') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'issued_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gfcbacfaf_new_issued_at
            AND (CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'approved_at') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'approved_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gfcbacfaf_new_approved_at
            AND (CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'consumed_at') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'consumed_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gfcbacfaf_new_consumed_at
            AND CAST(REPLACE(REPLACE((CASE WHEN ((CASE [__core__].core_json_type(d.delegation_scope_json,N'$',N'expires_at') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(d.delegation_scope_json,N'$',N'expires_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END),'T',' '),'Z','') AS datetime2(3))
                = DATEADD(second,@gfcbacfaf_new_delegation_lifetime_seconds,TRY_CONVERT(datetime2(3),@gfcbacfaf_new_consumed_at,127));
        IF @gfcbacfaf_present<>1 BEGIN THROW 50020,'Consumed challenge lacks its exact lifecycle',1; END;
    END;
 gfcbacfaf_continue:
 FETCH NEXT FROM gfcbacfaf_rows INTO @gfcbacfaf_new_actor_id,@gfcbacfaf_new_agent_binding_digest,@gfcbacfaf_new_agent_provider_id,@gfcbacfaf_new_agent_provider_plugin_id,@gfcbacfaf_new_agent_runtime_artifact_revision,@gfcbacfaf_new_approval_method,@gfcbacfaf_new_approved_at,@gfcbacfaf_new_authority_scope,@gfcbacfaf_new_challenge_id,@gfcbacfaf_new_command_name,@gfcbacfaf_new_command_origin,@gfcbacfaf_new_computer_allowance,@gfcbacfaf_new_computer_binding_digest,@gfcbacfaf_new_computer_output_flow_id,@gfcbacfaf_new_concurrency,@gfcbacfaf_new_consumed_at,@gfcbacfaf_new_delegation_id,@gfcbacfaf_new_delegation_lifetime_seconds,@gfcbacfaf_new_execution_profile,@gfcbacfaf_new_expires_at,@gfcbacfaf_new_fingerprint,@gfcbacfaf_new_host_generation_id,@gfcbacfaf_new_invocation_id,@gfcbacfaf_new_issued_at,@gfcbacfaf_new_job_id,@gfcbacfaf_new_limits_digest,@gfcbacfaf_new_memory_mode,@gfcbacfaf_new_memory_observe_provider_id,@gfcbacfaf_new_memory_plugin_id,@gfcbacfaf_new_memory_recall_provider_id,@gfcbacfaf_new_memory_scope_id,@gfcbacfaf_new_model_data_egress_class,@gfcbacfaf_new_model_id,@gfcbacfaf_new_model_provider_class,@gfcbacfaf_new_model_provider_id,@gfcbacfaf_new_model_provider_plugin_id,@gfcbacfaf_new_physical_resource_lock_id,@gfcbacfaf_new_plan_commitment,@gfcbacfaf_new_policy_digest,@gfcbacfaf_new_predicate_count,@gfcbacfaf_new_presenter_id,@gfcbacfaf_new_presenter_nonce,@gfcbacfaf_new_presenter_session_id,@gfcbacfaf_new_principal_class,@gfcbacfaf_new_remote_channel_json,@gfcbacfaf_new_request_schema_id,@gfcbacfaf_new_resource_descriptor_digest,@gfcbacfaf_new_resource_reference,@gfcbacfaf_new_response_construction_display_digest,@gfcbacfaf_new_response_construction_json,@gfcbacfaf_new_run_id,@gfcbacfaf_new_schema_id,@gfcbacfaf_new_schema_version,@gfcbacfaf_new_state,@gfcbacfaf_new_state_changed_at,@gfcbacfaf_new_warning_id,@gfcbacfaf_old_actor_id,@gfcbacfaf_old_agent_binding_digest,@gfcbacfaf_old_agent_provider_id,@gfcbacfaf_old_agent_provider_plugin_id,@gfcbacfaf_old_agent_runtime_artifact_revision,@gfcbacfaf_old_approval_method,@gfcbacfaf_old_authority_scope,@gfcbacfaf_old_challenge_id,@gfcbacfaf_old_command_name,@gfcbacfaf_old_command_origin,@gfcbacfaf_old_computer_allowance,@gfcbacfaf_old_computer_binding_digest,@gfcbacfaf_old_computer_output_flow_id,@gfcbacfaf_old_concurrency,@gfcbacfaf_old_delegation_lifetime_seconds,@gfcbacfaf_old_execution_profile,@gfcbacfaf_old_expires_at,@gfcbacfaf_old_fingerprint,@gfcbacfaf_old_host_generation_id,@gfcbacfaf_old_invocation_id,@gfcbacfaf_old_issued_at,@gfcbacfaf_old_limits_digest,@gfcbacfaf_old_memory_mode,@gfcbacfaf_old_memory_observe_provider_id,@gfcbacfaf_old_memory_plugin_id,@gfcbacfaf_old_memory_recall_provider_id,@gfcbacfaf_old_memory_scope_id,@gfcbacfaf_old_model_data_egress_class,@gfcbacfaf_old_model_id,@gfcbacfaf_old_model_provider_class,@gfcbacfaf_old_model_provider_id,@gfcbacfaf_old_model_provider_plugin_id,@gfcbacfaf_old_physical_resource_lock_id,@gfcbacfaf_old_plan_commitment,@gfcbacfaf_old_policy_digest,@gfcbacfaf_old_predicate_count,@gfcbacfaf_old_presenter_id,@gfcbacfaf_old_presenter_nonce,@gfcbacfaf_old_presenter_session_id,@gfcbacfaf_old_principal_class,@gfcbacfaf_old_remote_channel_json,@gfcbacfaf_old_request_schema_id,@gfcbacfaf_old_resource_descriptor_digest,@gfcbacfaf_old_resource_reference,@gfcbacfaf_old_response_construction_display_digest,@gfcbacfaf_old_response_construction_json,@gfcbacfaf_old_schema_id,@gfcbacfaf_old_schema_version,@gfcbacfaf_old_state,@gfcbacfaf_old_state_changed_at,@gfcbacfaf_old_warning_id;
 END;
 CLOSE gfcbacfaf_rows;
 DEALLOCATE gfcbacfaf_rows;
UPDATE target SET [schema_id]=i.[schema_id],[schema_version]=i.[schema_version],[invocation_id]=i.[invocation_id],[execution_profile]=i.[execution_profile],[state]=i.[state],[actor_id]=i.[actor_id],[command_name]=i.[command_name],[command_origin]=i.[command_origin],[authority_scope]=i.[authority_scope],[presenter_id]=i.[presenter_id],[approval_method]=i.[approval_method],[warning_id]=i.[warning_id],[presenter_nonce]=i.[presenter_nonce],[presenter_session_id]=i.[presenter_session_id],[host_generation_id]=i.[host_generation_id],[agent_provider_id]=i.[agent_provider_id],[agent_provider_plugin_id]=i.[agent_provider_plugin_id],[agent_runtime_artifact_revision]=i.[agent_runtime_artifact_revision],[model_provider_id]=i.[model_provider_id],[model_provider_plugin_id]=i.[model_provider_plugin_id],[model_id]=i.[model_id],[model_provider_class]=i.[model_provider_class],[model_data_egress_class]=i.[model_data_egress_class],[memory_mode]=i.[memory_mode],[memory_plugin_id]=i.[memory_plugin_id],[memory_recall_provider_id]=i.[memory_recall_provider_id],[memory_observe_provider_id]=i.[memory_observe_provider_id],[memory_scope_id]=i.[memory_scope_id],[resource_reference]=i.[resource_reference],[resource_descriptor_digest]=i.[resource_descriptor_digest],[principal_class]=i.[principal_class],[agent_binding_digest]=i.[agent_binding_digest],[computer_binding_digest]=i.[computer_binding_digest],[physical_resource_lock_id]=i.[physical_resource_lock_id],[policy_digest]=i.[policy_digest],[limits_digest]=i.[limits_digest],[predicate_count]=i.[predicate_count],[computer_output_flow_id]=i.[computer_output_flow_id],[concurrency]=i.[concurrency],[plan_commitment]=i.[plan_commitment],[fingerprint]=i.[fingerprint],[request_schema_id]=i.[request_schema_id],[computer_allowance]=i.[computer_allowance],[delegation_lifetime_seconds]=i.[delegation_lifetime_seconds],[issued_at]=i.[issued_at],[expires_at]=i.[expires_at],[state_changed_at]=i.[state_changed_at],[approved_at]=i.[approved_at],[consumed_at]=i.[consumed_at],[job_id]=i.[job_id],[run_id]=i.[run_id],[delegation_id]=i.[delegation_id],[invalidation_code]=i.[invalidation_code],[response_construction_json]=i.[response_construction_json],[response_construction_display_digest]=i.[response_construction_display_digest],[remote_channel_json]=i.[remote_channel_json] FROM agent_run_sequential_supervised_challenges target JOIN inserted i ON CONVERT(varbinary(max),target.[challenge_id])=CONVERT(varbinary(max),i.[challenge_id]);
END
/
CREATE TRIGGER computer_supervised_challenges_before_insert ON computer_supervised_challenges INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- direct_challenge_admission_insert
 SET NOCOUNT ON;
DECLARE @g6961dc5d_new_authority_scope nvarchar(max);
 DECLARE @g6961dc5d_new_physical_resource_lock_id nvarchar(71);
 DECLARE @g6961dc5d_new_state nvarchar(256);
 DECLARE @g6961dc5d_active_count BIGINT;
 DECLARE @g6961dc5d_tuple_count BIGINT;
 DECLARE g6961dc5d_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[authority_scope],i.[physical_resource_lock_id],i.[state] FROM inserted i;
 OPEN g6961dc5d_rows;
 FETCH NEXT FROM g6961dc5d_rows INTO @g6961dc5d_new_authority_scope,@g6961dc5d_new_physical_resource_lock_id,@g6961dc5d_new_state;
 WHILE @@FETCH_STATUS=0 BEGIN

    
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF @@ROWCOUNT<>1 BEGIN THROW 50021,'Challenge writer gate is unavailable',1; END;
    IF @g6961dc5d_new_state IN ('prepared','approved') BEGIN
        SELECT @g6961dc5d_active_count=(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')) ;
        IF @g6961dc5d_active_count>=256 BEGIN THROW 50021,'Shared challenge active limit reached',1; END;
        SELECT @g6961dc5d_tuple_count=(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=@g6961dc5d_new_authority_scope AND physical_resource_lock_id=@g6961dc5d_new_physical_resource_lock_id)
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=@g6961dc5d_new_authority_scope AND physical_resource_lock_id=@g6961dc5d_new_physical_resource_lock_id) ;
        IF @g6961dc5d_tuple_count<>0 BEGIN THROW 50021,'Shared challenge tuple is already active',1; END;
    END;
 g6961dc5d_continue:
 FETCH NEXT FROM g6961dc5d_rows INTO @g6961dc5d_new_authority_scope,@g6961dc5d_new_physical_resource_lock_id,@g6961dc5d_new_state;
 END;
 CLOSE g6961dc5d_rows;
 DEALLOCATE g6961dc5d_rows;
INSERT INTO computer_supervised_challenges ([schema_id],[challenge_id],[profile_id],[state],[actor_id],[command_name],[command_origin],[authority_scope],[presenter_id],[approval_method],[host_generation_id],[resource_reference],[physical_resource_lock_id],[binding_digest],[policy_digest],[limits_digest],[plan_commitment],[fingerprint],[request_schema_id],[warning_id],[issued_at],[expires_at],[state_changed_at],[approved_at],[consumed_at],[authority_id],[operation_id],[invalidation_code]) SELECT [schema_id],[challenge_id],[profile_id],[state],[actor_id],[command_name],[command_origin],[authority_scope],[presenter_id],[approval_method],[host_generation_id],[resource_reference],[physical_resource_lock_id],[binding_digest],[policy_digest],[limits_digest],[plan_commitment],[fingerprint],[request_schema_id],[warning_id],[issued_at],[expires_at],[state_changed_at],[approved_at],[consumed_at],[authority_id],[operation_id],[invalidation_code] FROM inserted;
END
/
CREATE TRIGGER computer_supervised_challenges_before_update ON computer_supervised_challenges INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- direct_challenge_admission_update
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[challenge_id])=CONVERT(varbinary(max),d.[challenge_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @gb0ffbc73_new_authority_scope nvarchar(max);
 DECLARE @gb0ffbc73_new_physical_resource_lock_id nvarchar(71);
 DECLARE @gb0ffbc73_new_state nvarchar(256);
 DECLARE @gb0ffbc73_old_challenge_id nvarchar(36);
 DECLARE @gb0ffbc73_active_count BIGINT;
 DECLARE @gb0ffbc73_tuple_count BIGINT;
 DECLARE gb0ffbc73_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[authority_scope],i.[physical_resource_lock_id],i.[state],d.[challenge_id] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[challenge_id])=CONVERT(varbinary(max),d.[challenge_id]);
 OPEN gb0ffbc73_rows;
 FETCH NEXT FROM gb0ffbc73_rows INTO @gb0ffbc73_new_authority_scope,@gb0ffbc73_new_physical_resource_lock_id,@gb0ffbc73_new_state,@gb0ffbc73_old_challenge_id;
 WHILE @@FETCH_STATUS=0 BEGIN

    
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF @@ROWCOUNT<>1 BEGIN THROW 50021,'Challenge writer gate is unavailable',1; END;
    IF @gb0ffbc73_new_state IN ('prepared','approved') BEGIN
        SELECT @gb0ffbc73_active_count=(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>@gb0ffbc73_old_challenge_id)
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')) ;
        IF @gb0ffbc73_active_count>=256 BEGIN THROW 50021,'Shared challenge active limit reached',1; END;
        SELECT @gb0ffbc73_tuple_count=(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>@gb0ffbc73_old_challenge_id
                    AND authority_scope=@gb0ffbc73_new_authority_scope AND physical_resource_lock_id=@gb0ffbc73_new_physical_resource_lock_id)
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=@gb0ffbc73_new_authority_scope AND physical_resource_lock_id=@gb0ffbc73_new_physical_resource_lock_id) ;
        IF @gb0ffbc73_tuple_count<>0 BEGIN THROW 50021,'Shared challenge tuple is already active',1; END;
    END;
 gb0ffbc73_continue:
 FETCH NEXT FROM gb0ffbc73_rows INTO @gb0ffbc73_new_authority_scope,@gb0ffbc73_new_physical_resource_lock_id,@gb0ffbc73_new_state,@gb0ffbc73_old_challenge_id;
 END;
 CLOSE gb0ffbc73_rows;
 DEALLOCATE gb0ffbc73_rows;
UPDATE target SET [schema_id]=i.[schema_id],[profile_id]=i.[profile_id],[state]=i.[state],[actor_id]=i.[actor_id],[command_name]=i.[command_name],[command_origin]=i.[command_origin],[authority_scope]=i.[authority_scope],[presenter_id]=i.[presenter_id],[approval_method]=i.[approval_method],[host_generation_id]=i.[host_generation_id],[resource_reference]=i.[resource_reference],[physical_resource_lock_id]=i.[physical_resource_lock_id],[binding_digest]=i.[binding_digest],[policy_digest]=i.[policy_digest],[limits_digest]=i.[limits_digest],[plan_commitment]=i.[plan_commitment],[fingerprint]=i.[fingerprint],[request_schema_id]=i.[request_schema_id],[warning_id]=i.[warning_id],[issued_at]=i.[issued_at],[expires_at]=i.[expires_at],[state_changed_at]=i.[state_changed_at],[approved_at]=i.[approved_at],[consumed_at]=i.[consumed_at],[authority_id]=i.[authority_id],[operation_id]=i.[operation_id],[invalidation_code]=i.[invalidation_code] FROM computer_supervised_challenges target JOIN inserted i ON CONVERT(varbinary(max),target.[challenge_id])=CONVERT(varbinary(max),i.[challenge_id]);
END
/
CREATE TRIGGER conversation_agent_turns_before_insert ON conversation_agent_turns INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- turn_history_cohort_guard_ins
 SET NOCOUNT ON;
DECLARE @g804a6eb8_new_accepted_event_id nvarchar(36);
 DECLARE @g804a6eb8_new_accepted_event_sequence BIGINT;
 DECLARE @g804a6eb8_new_conversation_id nvarchar(36);
 DECLARE @g804a6eb8_new_history_id nvarchar(36);
 DECLARE @g804a6eb8_new_turn_id nvarchar(36);
 DECLARE @g804a6eb8_matches BIGINT;
 DECLARE g804a6eb8_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[accepted_event_id],i.[accepted_event_sequence],i.[conversation_id],i.[history_id],i.[turn_id] FROM inserted i;
 OPEN g804a6eb8_rows;
 FETCH NEXT FROM g804a6eb8_rows INTO @g804a6eb8_new_accepted_event_id,@g804a6eb8_new_accepted_event_sequence,@g804a6eb8_new_conversation_id,@g804a6eb8_new_history_id,@g804a6eb8_new_turn_id;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=0 AND @g804a6eb8_new_history_id <> @g804a6eb8_new_history_id BEGIN
        THROW 50011,'Turn history is immutable',1;
    END;
    SELECT @g804a6eb8_matches=COUNT(*) FROM events e
    WHERE e.id=@g804a6eb8_new_accepted_event_id AND e.sequence=@g804a6eb8_new_accepted_event_sequence
        AND e.event_type='kernel.conversation.turn.accepted' AND e.source='kernel.conversation.runtime'
        AND ((CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string')
        AND (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'turn_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'turn_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)=@g804a6eb8_new_turn_id
        AND (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'conversation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'conversation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)=@g804a6eb8_new_conversation_id
        AND CASE WHEN ((CASE WHEN EXISTS(SELECT 1 FROM OPENJSON(e.payload_json,N'$') WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'managed')) THEN 1 ELSE 0 END)=1)
            THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.managed',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$.managed',N'history_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.managed',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$.managed',N'history_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)
            ELSE (SELECT history_id FROM core_storage_identity WHERE singleton=1) END = @g804a6eb8_new_history_id;
    IF @g804a6eb8_matches <> 1 BEGIN
        THROW 50012,'Turn history requires canonical acceptance',1;
    END;
 g804a6eb8_continue:
 FETCH NEXT FROM g804a6eb8_rows INTO @g804a6eb8_new_accepted_event_id,@g804a6eb8_new_accepted_event_sequence,@g804a6eb8_new_conversation_id,@g804a6eb8_new_history_id,@g804a6eb8_new_turn_id;
 END;
 CLOSE g804a6eb8_rows;
 DEALLOCATE g804a6eb8_rows;
INSERT INTO conversation_agent_turns ([turn_id],[conversation_id],[submitted_message_id],[submitted_content_object_id],[preset_id],[preset_revision],[preset_display_name],[agent_provider_id],[agent_provider_plugin_id],[conversation_authority_agent_provider_id],[conversation_authority_agent_provider_plugin_id],[web_presenter_session_id],[model_provider_id],[model_provider_plugin_id],[model_id],[execution_profile],[state],[revision],[command_origin],[claimed_generation_id],[agent_run_invocation_id],[job_id],[run_id],[move_id],[output_message_id],[output_content_object_id],[accepted_event_id],[accepted_event_sequence],[latest_event_id],[latest_event_sequence],[reason_code],[reason],[created_at],[updated_at],[started_at],[terminal_at],[history_id]) SELECT [turn_id],[conversation_id],[submitted_message_id],[submitted_content_object_id],[preset_id],[preset_revision],[preset_display_name],[agent_provider_id],[agent_provider_plugin_id],[conversation_authority_agent_provider_id],[conversation_authority_agent_provider_plugin_id],[web_presenter_session_id],[model_provider_id],[model_provider_plugin_id],[model_id],[execution_profile],[state],[revision],[command_origin],[claimed_generation_id],[agent_run_invocation_id],[job_id],[run_id],[move_id],[output_message_id],[output_content_object_id],[accepted_event_id],[accepted_event_sequence],[latest_event_id],[latest_event_sequence],[reason_code],[reason],[created_at],[updated_at],[started_at],[terminal_at],[history_id] FROM inserted;
END
/
CREATE TRIGGER conversation_agent_turns_before_update ON conversation_agent_turns INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- turn_history_cohort_guard_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[turn_id])=CONVERT(varbinary(max),d.[turn_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g16855334_new_accepted_event_id nvarchar(36);
 DECLARE @g16855334_new_accepted_event_sequence BIGINT;
 DECLARE @g16855334_new_conversation_id nvarchar(36);
 DECLARE @g16855334_new_history_id nvarchar(36);
 DECLARE @g16855334_new_turn_id nvarchar(36);
 DECLARE @g16855334_old_history_id nvarchar(36);
 DECLARE @g16855334_matches BIGINT;
 DECLARE g16855334_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[accepted_event_id],i.[accepted_event_sequence],i.[conversation_id],i.[history_id],i.[turn_id],d.[history_id] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[turn_id])=CONVERT(varbinary(max),d.[turn_id]);
 OPEN g16855334_rows;
 FETCH NEXT FROM g16855334_rows INTO @g16855334_new_accepted_event_id,@g16855334_new_accepted_event_sequence,@g16855334_new_conversation_id,@g16855334_new_history_id,@g16855334_new_turn_id,@g16855334_old_history_id;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND @g16855334_new_history_id <> @g16855334_old_history_id BEGIN
        THROW 50011,'Turn history is immutable',1;
    END;
    SELECT @g16855334_matches=COUNT(*) FROM events e
    WHERE e.id=@g16855334_new_accepted_event_id AND e.sequence=@g16855334_new_accepted_event_sequence
        AND e.event_type='kernel.conversation.turn.accepted' AND e.source='kernel.conversation.runtime'
        AND ((CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string')
        AND (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'turn_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'turn_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)=@g16855334_new_turn_id
        AND (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'conversation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'conversation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)=@g16855334_new_conversation_id
        AND CASE WHEN ((CASE WHEN EXISTS(SELECT 1 FROM OPENJSON(e.payload_json,N'$') WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'managed')) THEN 1 ELSE 0 END)=1)
            THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.managed',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$.managed',N'history_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.managed',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$.managed',N'history_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)
            ELSE (SELECT history_id FROM core_storage_identity WHERE singleton=1) END = @g16855334_new_history_id;
    IF @g16855334_matches <> 1 BEGIN
        THROW 50012,'Turn history requires canonical acceptance',1;
    END;
 g16855334_continue:
 FETCH NEXT FROM g16855334_rows INTO @g16855334_new_accepted_event_id,@g16855334_new_accepted_event_sequence,@g16855334_new_conversation_id,@g16855334_new_history_id,@g16855334_new_turn_id,@g16855334_old_history_id;
 END;
 CLOSE g16855334_rows;
 DEALLOCATE g16855334_rows;
UPDATE target SET [conversation_id]=i.[conversation_id],[submitted_message_id]=i.[submitted_message_id],[submitted_content_object_id]=i.[submitted_content_object_id],[preset_id]=i.[preset_id],[preset_revision]=i.[preset_revision],[preset_display_name]=i.[preset_display_name],[agent_provider_id]=i.[agent_provider_id],[agent_provider_plugin_id]=i.[agent_provider_plugin_id],[conversation_authority_agent_provider_id]=i.[conversation_authority_agent_provider_id],[conversation_authority_agent_provider_plugin_id]=i.[conversation_authority_agent_provider_plugin_id],[web_presenter_session_id]=i.[web_presenter_session_id],[model_provider_id]=i.[model_provider_id],[model_provider_plugin_id]=i.[model_provider_plugin_id],[model_id]=i.[model_id],[execution_profile]=i.[execution_profile],[state]=i.[state],[revision]=i.[revision],[command_origin]=i.[command_origin],[claimed_generation_id]=i.[claimed_generation_id],[agent_run_invocation_id]=i.[agent_run_invocation_id],[job_id]=i.[job_id],[run_id]=i.[run_id],[move_id]=i.[move_id],[output_message_id]=i.[output_message_id],[output_content_object_id]=i.[output_content_object_id],[accepted_event_id]=i.[accepted_event_id],[accepted_event_sequence]=i.[accepted_event_sequence],[latest_event_id]=i.[latest_event_id],[latest_event_sequence]=i.[latest_event_sequence],[reason_code]=i.[reason_code],[reason]=i.[reason],[created_at]=i.[created_at],[updated_at]=i.[updated_at],[started_at]=i.[started_at],[terminal_at]=i.[terminal_at],[history_id]=i.[history_id] FROM conversation_agent_turns target JOIN inserted i ON CONVERT(varbinary(max),target.[turn_id])=CONVERT(varbinary(max),i.[turn_id]);
END
/
CREATE TRIGGER conversation_input_controls_before_insert ON conversation_input_controls INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- input_control_history_guard_ins
 SET NOCOUNT ON;
DECLARE @g5ed006f9_new_history_id nvarchar(36);
 DECLARE @g5ed006f9_new_latest_event_id nvarchar(36);
 DECLARE @g5ed006f9_new_session_id nvarchar(36);
 DECLARE @g5ed006f9_matching_facts BIGINT;
 DECLARE g5ed006f9_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[history_id],i.[latest_event_id],i.[session_id] FROM inserted i;
 OPEN g5ed006f9_rows;
 FETCH NEXT FROM g5ed006f9_rows INTO @g5ed006f9_new_history_id,@g5ed006f9_new_latest_event_id,@g5ed006f9_new_session_id;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=0 AND @g5ed006f9_new_history_id<>@g5ed006f9_new_history_id BEGIN
        THROW 50013,'Queue control history is immutable',1;
    END;
    SELECT @g5ed006f9_matching_facts=COUNT(*) FROM events e WHERE e.id=@g5ed006f9_new_latest_event_id
        AND e.event_type='kernel.conversation_inputs.control.updated'
        AND e.source='kernel.conversation_inputs'
        AND ((CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'session_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'session_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(e.payload_json,N'$',N'session_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g5ed006f9_new_session_id AND (([__core__].core_json_scalar(e.payload_json,N'$',N'history_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g5ed006f9_new_history_id);
    IF @g5ed006f9_matching_facts<>1 BEGIN
        THROW 50014,'Queue control history requires its canonical event',1;
    END;
 g5ed006f9_continue:
 FETCH NEXT FROM g5ed006f9_rows INTO @g5ed006f9_new_history_id,@g5ed006f9_new_latest_event_id,@g5ed006f9_new_session_id;
 END;
 CLOSE g5ed006f9_rows;
 DEALLOCATE g5ed006f9_rows;
INSERT INTO conversation_input_controls ([session_id],[history_id],[revision],[paused],[reviewed_turn_id],[latest_event_id]) SELECT [session_id],[history_id],[revision],[paused],[reviewed_turn_id],[latest_event_id] FROM inserted;
END
/
CREATE TRIGGER conversation_input_controls_before_update ON conversation_input_controls INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- input_control_history_guard_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[history_id])=CONVERT(varbinary(max),d.[history_id]) AND CONVERT(varbinary(max),i.[session_id])=CONVERT(varbinary(max),d.[session_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g2f7d4b37_new_history_id nvarchar(36);
 DECLARE @g2f7d4b37_new_latest_event_id nvarchar(36);
 DECLARE @g2f7d4b37_new_session_id nvarchar(36);
 DECLARE @g2f7d4b37_old_history_id nvarchar(36);
 DECLARE @g2f7d4b37_matching_facts BIGINT;
 DECLARE g2f7d4b37_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[history_id],i.[latest_event_id],i.[session_id],d.[history_id] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[history_id])=CONVERT(varbinary(max),d.[history_id]) AND CONVERT(varbinary(max),i.[session_id])=CONVERT(varbinary(max),d.[session_id]);
 OPEN g2f7d4b37_rows;
 FETCH NEXT FROM g2f7d4b37_rows INTO @g2f7d4b37_new_history_id,@g2f7d4b37_new_latest_event_id,@g2f7d4b37_new_session_id,@g2f7d4b37_old_history_id;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND @g2f7d4b37_new_history_id<>@g2f7d4b37_old_history_id BEGIN
        THROW 50013,'Queue control history is immutable',1;
    END;
    SELECT @g2f7d4b37_matching_facts=COUNT(*) FROM events e WHERE e.id=@g2f7d4b37_new_latest_event_id
        AND e.event_type='kernel.conversation_inputs.control.updated'
        AND e.source='kernel.conversation_inputs'
        AND ((CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'session_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'session_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(e.payload_json,N'$',N'session_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g2f7d4b37_new_session_id AND (([__core__].core_json_scalar(e.payload_json,N'$',N'history_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g2f7d4b37_new_history_id);
    IF @g2f7d4b37_matching_facts<>1 BEGIN
        THROW 50014,'Queue control history requires its canonical event',1;
    END;
 g2f7d4b37_continue:
 FETCH NEXT FROM g2f7d4b37_rows INTO @g2f7d4b37_new_history_id,@g2f7d4b37_new_latest_event_id,@g2f7d4b37_new_session_id,@g2f7d4b37_old_history_id;
 END;
 CLOSE g2f7d4b37_rows;
 DEALLOCATE g2f7d4b37_rows;
UPDATE target SET [revision]=i.[revision],[paused]=i.[paused],[reviewed_turn_id]=i.[reviewed_turn_id],[latest_event_id]=i.[latest_event_id] FROM conversation_input_controls target JOIN inserted i ON CONVERT(varbinary(max),target.[history_id])=CONVERT(varbinary(max),i.[history_id]) AND CONVERT(varbinary(max),target.[session_id])=CONVERT(varbinary(max),i.[session_id]);
END
/
