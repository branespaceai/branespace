CREATE TRIGGER agent_run_sequential_delegations_before_delete ON agent_run_sequential_delegations INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_delegation_guard_del
 SET NOCOUNT ON;
DECLARE @ga568b3f1_old_allowance_reserved BIGINT;
 DECLARE @ga568b3f1_old_challenge_id nvarchar(36);
 DECLARE @ga568b3f1_old_delegation_id nvarchar(36);
 DECLARE @ga568b3f1_old_delegation_scope_digest nvarchar(71);
 DECLARE @ga568b3f1_old_delegation_scope_json nvarchar(max);
 DECLARE @ga568b3f1_old_invocation_id nvarchar(36);
 DECLARE @ga568b3f1_old_job_id nvarchar(36);
 DECLARE @ga568b3f1_old_revision BIGINT;
 DECLARE @ga568b3f1_old_run_id nvarchar(36);
 DECLARE @ga568b3f1_old_schema_id nvarchar(256);
 DECLARE @ga568b3f1_old_schema_version TINYINT;
 DECLARE @ga568b3f1_old_state nvarchar(11);
 DECLARE @ga568b3f1_old_state_changed_at nvarchar(24);
 DECLARE @ga568b3f1_present BIGINT;
 DECLARE @ga568b3f1_moved BIGINT;
 DECLARE ga568b3f1_rows CURSOR LOCAL FAST_FORWARD FOR SELECT d.[allowance_reserved],d.[challenge_id],d.[delegation_id],d.[delegation_scope_digest],d.[delegation_scope_json],d.[invocation_id],d.[job_id],d.[revision],d.[run_id],d.[schema_id],d.[schema_version],d.[state],d.[state_changed_at] FROM deleted d;
 OPEN ga568b3f1_rows;
 FETCH NEXT FROM ga568b3f1_rows INTO @ga568b3f1_old_allowance_reserved,@ga568b3f1_old_challenge_id,@ga568b3f1_old_delegation_id,@ga568b3f1_old_delegation_scope_digest,@ga568b3f1_old_delegation_scope_json,@ga568b3f1_old_invocation_id,@ga568b3f1_old_job_id,@ga568b3f1_old_revision,@ga568b3f1_old_run_id,@ga568b3f1_old_schema_id,@ga568b3f1_old_schema_version,@ga568b3f1_old_state,@ga568b3f1_old_state_changed_at;
 WHILE @@FETCH_STATUS=0 BEGIN



    IF 1=1 BEGIN
        THROW 50017,'Delegation records are durable',1;
    END ELSE IF 1=0 BEGIN
        IF @ga568b3f1_old_schema_id<>@ga568b3f1_old_schema_id OR @ga568b3f1_old_schema_version<>@ga568b3f1_old_schema_version
            OR @ga568b3f1_old_delegation_id<>@ga568b3f1_old_delegation_id OR @ga568b3f1_old_challenge_id<>@ga568b3f1_old_challenge_id
            OR @ga568b3f1_old_invocation_id<>@ga568b3f1_old_invocation_id OR @ga568b3f1_old_job_id<>@ga568b3f1_old_job_id OR @ga568b3f1_old_run_id<>@ga568b3f1_old_run_id
            OR (CASE WHEN CONVERT(varbinary(max),@ga568b3f1_old_delegation_scope_json)=CONVERT(varbinary(max),@ga568b3f1_old_delegation_scope_json) THEN 0 WHEN @ga568b3f1_old_delegation_scope_json IS NULL OR @ga568b3f1_old_delegation_scope_json IS NULL THEN NULL ELSE 1 END)<>0
            OR @ga568b3f1_old_delegation_scope_digest<>@ga568b3f1_old_delegation_scope_digest
            OR @ga568b3f1_old_state IN ('closed','quarantined') OR @ga568b3f1_old_revision<>@ga568b3f1_old_revision+1
            OR @ga568b3f1_old_state_changed_at<@ga568b3f1_old_state_changed_at OR @ga568b3f1_old_allowance_reserved<@ga568b3f1_old_allowance_reserved BEGIN
            THROW 50017,'Delegation mutation is incoherent',1;
        END;
    END ELSE BEGIN
        SELECT @ga568b3f1_present=COUNT(*) FROM jobs j JOIN runs r ON r.job_id=j.id
        WHERE j.id=@ga568b3f1_old_job_id AND r.id=@ga568b3f1_old_run_id AND (CASE WHEN CONVERT(varbinary(max),j.job_type)=CONVERT(varbinary(max),N'agent.run.v1') THEN 0 WHEN j.job_type IS NULL OR 'agent.run.v1' IS NULL THEN NULL ELSE 1 END)=0
            AND j.state='running' AND r.state='running'
            AND (((CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'schema_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'schema_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)='agent.run.sequential.job_metadata.v1'
                AND (CASE WHEN ((CASE [__core__].core_json_type(@ga568b3f1_old_delegation_scope_json,N'$',N'command_origin') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@ga568b3f1_old_delegation_scope_json,N'$',N'command_origin',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IN ('local.cli','local.http'))
                OR ((CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'schema_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'schema_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)='agent.run.remote_channel.job_metadata.v1'
                    AND (CASE WHEN ((CASE [__core__].core_json_type(@ga568b3f1_old_delegation_scope_json,N'$',N'command_origin') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@ga568b3f1_old_delegation_scope_json,N'$',N'command_origin',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)='remote.channel'
                    AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$.initiator',N'actor_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$.initiator',N'actor_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=
                        (CASE WHEN ((CASE [__core__].core_json_type(@ga568b3f1_old_delegation_scope_json,N'$',N'actor_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@ga568b3f1_old_delegation_scope_json,N'$',N'actor_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)
                    AND ([__core__].core_json_equal([__core__].core_json_fragment(j.payload_json,N'$.initiator',N'remote_channel'),[__core__].core_json_fragment(@ga568b3f1_old_delegation_scope_json,N'$',N'remote_channel'))=1)))
            AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@ga568b3f1_old_invocation_id
            AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'delegation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'delegation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@ga568b3f1_old_delegation_id
            AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'delegation_scope_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'delegation_scope_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@ga568b3f1_old_delegation_scope_digest
            AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'plan_commitment') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'plan_commitment',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=
                (CASE WHEN ((CASE [__core__].core_json_type(@ga568b3f1_old_delegation_scope_json,N'$',N'plan_commitment') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@ga568b3f1_old_delegation_scope_json,N'$',N'plan_commitment',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END);
        SELECT @ga568b3f1_moved=COUNT(*) FROM moves WHERE run_id=@ga568b3f1_old_run_id;
        IF @ga568b3f1_present<>1 OR @ga568b3f1_moved<>0 BEGIN
            THROW 50017,'Delegation requires its exact zero-Move lifecycle',1;
        END;
    END;
 ga568b3f1_continue:
 FETCH NEXT FROM ga568b3f1_rows INTO @ga568b3f1_old_allowance_reserved,@ga568b3f1_old_challenge_id,@ga568b3f1_old_delegation_id,@ga568b3f1_old_delegation_scope_digest,@ga568b3f1_old_delegation_scope_json,@ga568b3f1_old_invocation_id,@ga568b3f1_old_job_id,@ga568b3f1_old_revision,@ga568b3f1_old_run_id,@ga568b3f1_old_schema_id,@ga568b3f1_old_schema_version,@ga568b3f1_old_state,@ga568b3f1_old_state_changed_at;
 END;
 CLOSE ga568b3f1_rows;
 DEALLOCATE ga568b3f1_rows;
DELETE target FROM agent_run_sequential_delegations target JOIN deleted d ON CONVERT(varbinary(max),target.[delegation_id])=CONVERT(varbinary(max),d.[delegation_id]);
END
/
