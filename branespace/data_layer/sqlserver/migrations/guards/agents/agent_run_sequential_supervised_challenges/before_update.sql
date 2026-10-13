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
