CREATE TRIGGER agent_run_sequential_delegations_after_insert ON agent_run_sequential_delegations AFTER INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_prefix_initialize
 SET NOCOUNT ON;
DECLARE @gc4ed52ed_new_delegation_id nvarchar(36);
 DECLARE @gc4ed52ed_new_run_id nvarchar(36);
 DECLARE gc4ed52ed_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[delegation_id],i.[run_id] FROM inserted i;
 OPEN gc4ed52ed_rows;
 FETCH NEXT FROM gc4ed52ed_rows INTO @gc4ed52ed_new_delegation_id,@gc4ed52ed_new_run_id;
 WHILE @@FETCH_STATUS=0 BEGIN
INSERT INTO agent_run_sequential_move_prefixes(delegation_id,run_id) VALUES (@gc4ed52ed_new_delegation_id,@gc4ed52ed_new_run_id);
 gc4ed52ed_continue:
 FETCH NEXT FROM gc4ed52ed_rows INTO @gc4ed52ed_new_delegation_id,@gc4ed52ed_new_run_id;
 END;
 CLOSE gc4ed52ed_rows;
 DEALLOCATE gc4ed52ed_rows;

END
/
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
CREATE TRIGGER agent_run_sequential_delegations_before_insert ON agent_run_sequential_delegations INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_delegation_shape_ins
 SET NOCOUNT ON;
DECLARE @gc16e0c38_new_active_operation_id nvarchar(36);
 DECLARE @gc16e0c38_new_allowance_reserved BIGINT;
 DECLARE @gc16e0c38_new_challenge_id nvarchar(36);
 DECLARE @gc16e0c38_new_delegation_id nvarchar(36);
 DECLARE @gc16e0c38_new_delegation_scope_digest nvarchar(71);
 DECLARE @gc16e0c38_new_delegation_scope_json nvarchar(max);
 DECLARE @gc16e0c38_new_invocation_id nvarchar(36);
 DECLARE @gc16e0c38_new_job_id nvarchar(36);
 DECLARE @gc16e0c38_new_run_id nvarchar(36);
 DECLARE @gc16e0c38_new_state nvarchar(11);
 DECLARE @gc16e0c38_new_state_changed_at nvarchar(24);
 DECLARE @gc16e0c38_new_terminal_at nvarchar(24);
 DECLARE @gc16e0c38_new_terminal_reason nvarchar(32);
 DECLARE @gc16e0c38_valid BIGINT;
 DECLARE @gc16e0c38_allowance BIGINT;
 DECLARE gc16e0c38_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[active_operation_id],i.[allowance_reserved],i.[challenge_id],i.[delegation_id],i.[delegation_scope_digest],i.[delegation_scope_json],i.[invocation_id],i.[job_id],i.[run_id],i.[state],i.[state_changed_at],i.[terminal_at],i.[terminal_reason] FROM inserted i;
 OPEN gc16e0c38_rows;
 FETCH NEXT FROM gc16e0c38_rows INTO @gc16e0c38_new_active_operation_id,@gc16e0c38_new_allowance_reserved,@gc16e0c38_new_challenge_id,@gc16e0c38_new_delegation_id,@gc16e0c38_new_delegation_scope_digest,@gc16e0c38_new_delegation_scope_json,@gc16e0c38_new_invocation_id,@gc16e0c38_new_job_id,@gc16e0c38_new_run_id,@gc16e0c38_new_state,@gc16e0c38_new_state_changed_at,@gc16e0c38_new_terminal_at,@gc16e0c38_new_terminal_reason;
 WHILE @@FETCH_STATUS=0 BEGIN



    SELECT @gc16e0c38_valid=COUNT(*) WHERE
        REGEXP_LIKE(@gc16e0c38_new_delegation_scope_digest, '^sha256:[0-9a-f]{64}$', 'c')
        AND ((CASE ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='object' AND (CASE ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'delegation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'delegation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'delegation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gc16e0c38_new_delegation_id AND (CASE ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'challenge_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'challenge_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'challenge_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gc16e0c38_new_challenge_id AND (CASE ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gc16e0c38_new_invocation_id AND (CASE ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'job_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'job_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'job_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gc16e0c38_new_job_id AND (CASE ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'run_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'run_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'run_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gc16e0c38_new_run_id AND ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'schema_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' AND (([__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'schema_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 IN ('computer.execute.run_delegation_scope.v1','computer.execute.remote_channel.run_scope.v1') AND (CASE ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'schema_version') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'schema_version') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='number' AND ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'schema_version') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'schema_version',N'2'))=1 AND (CASE ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'concurrency') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'concurrency') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='number' AND ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'concurrency') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'concurrency',N'2'))=1 AND (CASE ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'allowance_total') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'allowance_total') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='number' AND ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'allowance_total') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'allowance_total',N'2')) >= 1 AND ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'allowance_total') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'allowance_total',N'2')) <= 9007199254740991 AND (CASE ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'predicate_count') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'predicate_count') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='number' AND ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'predicate_count') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'predicate_count',N'2')) >= 1 AND ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'predicate_count') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'predicate_count',N'2')) <= 16 AND (CASE ((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'consumed_at') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc16e0c38_new_delegation_scope_json,N'$',N'consumed_at') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'consumed_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 <= @gc16e0c38_new_state_changed_at)
        AND (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'allowance_total',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)))
            =ROUND((TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'allowance_total',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))),0,1)
        AND (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'predicate_count',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)))
            =ROUND((TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'predicate_count',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))),0,1);
    IF @gc16e0c38_valid<>1 BEGIN THROW 50016,'Delegation scope projection is inconsistent',1; END;
    SELECT @gc16e0c38_allowance=(TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@gc16e0c38_new_delegation_scope_json,N'$',N'allowance_total',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))) ;
    IF @gc16e0c38_new_allowance_reserved>@gc16e0c38_allowance
        OR (@gc16e0c38_new_state IN ('active','expired') AND @gc16e0c38_new_allowance_reserved>=@gc16e0c38_allowance)
        OR (@gc16e0c38_new_state='exhausted' AND @gc16e0c38_new_allowance_reserved<>@gc16e0c38_allowance) BEGIN
        THROW 50016,'Delegation allowance is inconsistent',1;
    END;
    SELECT @gc16e0c38_valid=COUNT(*) WHERE
        (@gc16e0c38_new_state IN ('active','exhausted','expired','revoked') AND @gc16e0c38_new_terminal_at IS NULL AND @gc16e0c38_new_terminal_reason IS NULL)
        OR (@gc16e0c38_new_state='closed' AND @gc16e0c38_new_active_operation_id IS NULL AND @gc16e0c38_new_terminal_at=@gc16e0c38_new_state_changed_at
            AND @gc16e0c38_new_terminal_reason IN ('run_completed','run_failed','run_cancelled'))
        OR (@gc16e0c38_new_state='quarantined' AND @gc16e0c38_new_active_operation_id IS NOT NULL AND @gc16e0c38_new_terminal_at=@gc16e0c38_new_state_changed_at
            AND @gc16e0c38_new_terminal_reason='computer_outcome_unknown');
    IF @gc16e0c38_valid<>1 BEGIN THROW 50016,'Delegation terminal projection is inconsistent',1; END;
 gc16e0c38_continue:
 FETCH NEXT FROM gc16e0c38_rows INTO @gc16e0c38_new_active_operation_id,@gc16e0c38_new_allowance_reserved,@gc16e0c38_new_challenge_id,@gc16e0c38_new_delegation_id,@gc16e0c38_new_delegation_scope_digest,@gc16e0c38_new_delegation_scope_json,@gc16e0c38_new_invocation_id,@gc16e0c38_new_job_id,@gc16e0c38_new_run_id,@gc16e0c38_new_state,@gc16e0c38_new_state_changed_at,@gc16e0c38_new_terminal_at,@gc16e0c38_new_terminal_reason;
 END;
 CLOSE gc16e0c38_rows;
 DEALLOCATE gc16e0c38_rows;
-- sequential_delegation_guard_ins
 SET NOCOUNT ON;
DECLARE @g0929fbea_new_allowance_reserved BIGINT;
 DECLARE @g0929fbea_new_challenge_id nvarchar(36);
 DECLARE @g0929fbea_new_delegation_id nvarchar(36);
 DECLARE @g0929fbea_new_delegation_scope_digest nvarchar(71);
 DECLARE @g0929fbea_new_delegation_scope_json nvarchar(max);
 DECLARE @g0929fbea_new_invocation_id nvarchar(36);
 DECLARE @g0929fbea_new_job_id nvarchar(36);
 DECLARE @g0929fbea_new_revision BIGINT;
 DECLARE @g0929fbea_new_run_id nvarchar(36);
 DECLARE @g0929fbea_new_schema_id nvarchar(256);
 DECLARE @g0929fbea_new_schema_version TINYINT;
 DECLARE @g0929fbea_new_state nvarchar(11);
 DECLARE @g0929fbea_new_state_changed_at nvarchar(24);
 DECLARE @g0929fbea_present BIGINT;
 DECLARE @g0929fbea_moved BIGINT;
 DECLARE g0929fbea_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[allowance_reserved],i.[challenge_id],i.[delegation_id],i.[delegation_scope_digest],i.[delegation_scope_json],i.[invocation_id],i.[job_id],i.[revision],i.[run_id],i.[schema_id],i.[schema_version],i.[state],i.[state_changed_at] FROM inserted i;
 OPEN g0929fbea_rows;
 FETCH NEXT FROM g0929fbea_rows INTO @g0929fbea_new_allowance_reserved,@g0929fbea_new_challenge_id,@g0929fbea_new_delegation_id,@g0929fbea_new_delegation_scope_digest,@g0929fbea_new_delegation_scope_json,@g0929fbea_new_invocation_id,@g0929fbea_new_job_id,@g0929fbea_new_revision,@g0929fbea_new_run_id,@g0929fbea_new_schema_id,@g0929fbea_new_schema_version,@g0929fbea_new_state,@g0929fbea_new_state_changed_at;
 WHILE @@FETCH_STATUS=0 BEGIN



    IF 1=0 BEGIN
        THROW 50017,'Delegation records are durable',1;
    END ELSE IF 1=0 BEGIN
        IF @g0929fbea_new_schema_id<>@g0929fbea_new_schema_id OR @g0929fbea_new_schema_version<>@g0929fbea_new_schema_version
            OR @g0929fbea_new_delegation_id<>@g0929fbea_new_delegation_id OR @g0929fbea_new_challenge_id<>@g0929fbea_new_challenge_id
            OR @g0929fbea_new_invocation_id<>@g0929fbea_new_invocation_id OR @g0929fbea_new_job_id<>@g0929fbea_new_job_id OR @g0929fbea_new_run_id<>@g0929fbea_new_run_id
            OR (CASE WHEN CONVERT(varbinary(max),@g0929fbea_new_delegation_scope_json)=CONVERT(varbinary(max),@g0929fbea_new_delegation_scope_json) THEN 0 WHEN @g0929fbea_new_delegation_scope_json IS NULL OR @g0929fbea_new_delegation_scope_json IS NULL THEN NULL ELSE 1 END)<>0
            OR @g0929fbea_new_delegation_scope_digest<>@g0929fbea_new_delegation_scope_digest
            OR @g0929fbea_new_state IN ('closed','quarantined') OR @g0929fbea_new_revision<>@g0929fbea_new_revision+1
            OR @g0929fbea_new_state_changed_at<@g0929fbea_new_state_changed_at OR @g0929fbea_new_allowance_reserved<@g0929fbea_new_allowance_reserved BEGIN
            THROW 50017,'Delegation mutation is incoherent',1;
        END;
    END ELSE BEGIN
        SELECT @g0929fbea_present=COUNT(*) FROM jobs j JOIN runs r ON r.job_id=j.id
        WHERE j.id=@g0929fbea_new_job_id AND r.id=@g0929fbea_new_run_id AND (CASE WHEN CONVERT(varbinary(max),j.job_type)=CONVERT(varbinary(max),N'agent.run.v1') THEN 0 WHEN j.job_type IS NULL OR 'agent.run.v1' IS NULL THEN NULL ELSE 1 END)=0
            AND j.state='running' AND r.state='running'
            AND (((CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'schema_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'schema_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)='agent.run.sequential.job_metadata.v1'
                AND (CASE WHEN ((CASE [__core__].core_json_type(@g0929fbea_new_delegation_scope_json,N'$',N'command_origin') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g0929fbea_new_delegation_scope_json,N'$',N'command_origin',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IN ('local.cli','local.http'))
                OR ((CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'schema_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'schema_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)='agent.run.remote_channel.job_metadata.v1'
                    AND (CASE WHEN ((CASE [__core__].core_json_type(@g0929fbea_new_delegation_scope_json,N'$',N'command_origin') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g0929fbea_new_delegation_scope_json,N'$',N'command_origin',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)='remote.channel'
                    AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$.initiator',N'actor_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$.initiator',N'actor_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=
                        (CASE WHEN ((CASE [__core__].core_json_type(@g0929fbea_new_delegation_scope_json,N'$',N'actor_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g0929fbea_new_delegation_scope_json,N'$',N'actor_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)
                    AND ([__core__].core_json_equal([__core__].core_json_fragment(j.payload_json,N'$.initiator',N'remote_channel'),[__core__].core_json_fragment(@g0929fbea_new_delegation_scope_json,N'$',N'remote_channel'))=1)))
            AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@g0929fbea_new_invocation_id
            AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'delegation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'delegation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@g0929fbea_new_delegation_id
            AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'delegation_scope_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'delegation_scope_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@g0929fbea_new_delegation_scope_digest
            AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'plan_commitment') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'plan_commitment',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=
                (CASE WHEN ((CASE [__core__].core_json_type(@g0929fbea_new_delegation_scope_json,N'$',N'plan_commitment') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g0929fbea_new_delegation_scope_json,N'$',N'plan_commitment',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END);
        SELECT @g0929fbea_moved=COUNT(*) FROM moves WHERE run_id=@g0929fbea_new_run_id;
        IF @g0929fbea_present<>1 OR @g0929fbea_moved<>0 BEGIN
            THROW 50017,'Delegation requires its exact zero-Move lifecycle',1;
        END;
    END;
 g0929fbea_continue:
 FETCH NEXT FROM g0929fbea_rows INTO @g0929fbea_new_allowance_reserved,@g0929fbea_new_challenge_id,@g0929fbea_new_delegation_id,@g0929fbea_new_delegation_scope_digest,@g0929fbea_new_delegation_scope_json,@g0929fbea_new_invocation_id,@g0929fbea_new_job_id,@g0929fbea_new_revision,@g0929fbea_new_run_id,@g0929fbea_new_schema_id,@g0929fbea_new_schema_version,@g0929fbea_new_state,@g0929fbea_new_state_changed_at;
 END;
 CLOSE g0929fbea_rows;
 DEALLOCATE g0929fbea_rows;
INSERT INTO agent_run_sequential_delegations ([schema_id],[schema_version],[delegation_id],[challenge_id],[invocation_id],[job_id],[run_id],[delegation_scope_json],[delegation_scope_digest],[state],[revision],[allowance_reserved],[next_allowance_ordinal],[active_operation_id],[state_changed_at],[terminal_at],[terminal_reason]) SELECT [schema_id],[schema_version],[delegation_id],[challenge_id],[invocation_id],[job_id],[run_id],[delegation_scope_json],[delegation_scope_digest],[state],[revision],[allowance_reserved],[next_allowance_ordinal],[active_operation_id],[state_changed_at],[terminal_at],[terminal_reason] FROM inserted;
END
/
CREATE TRIGGER agent_run_sequential_delegations_before_update ON agent_run_sequential_delegations INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_delegation_shape_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[delegation_id])=CONVERT(varbinary(max),d.[delegation_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g7e741330_new_active_operation_id nvarchar(36);
 DECLARE @g7e741330_new_allowance_reserved BIGINT;
 DECLARE @g7e741330_new_challenge_id nvarchar(36);
 DECLARE @g7e741330_new_delegation_id nvarchar(36);
 DECLARE @g7e741330_new_delegation_scope_digest nvarchar(71);
 DECLARE @g7e741330_new_delegation_scope_json nvarchar(max);
 DECLARE @g7e741330_new_invocation_id nvarchar(36);
 DECLARE @g7e741330_new_job_id nvarchar(36);
 DECLARE @g7e741330_new_run_id nvarchar(36);
 DECLARE @g7e741330_new_state nvarchar(11);
 DECLARE @g7e741330_new_state_changed_at nvarchar(24);
 DECLARE @g7e741330_new_terminal_at nvarchar(24);
 DECLARE @g7e741330_new_terminal_reason nvarchar(32);
 DECLARE @g7e741330_valid BIGINT;
 DECLARE @g7e741330_allowance BIGINT;
 DECLARE g7e741330_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[active_operation_id],i.[allowance_reserved],i.[challenge_id],i.[delegation_id],i.[delegation_scope_digest],i.[delegation_scope_json],i.[invocation_id],i.[job_id],i.[run_id],i.[state],i.[state_changed_at],i.[terminal_at],i.[terminal_reason] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[delegation_id])=CONVERT(varbinary(max),d.[delegation_id]);
 OPEN g7e741330_rows;
 FETCH NEXT FROM g7e741330_rows INTO @g7e741330_new_active_operation_id,@g7e741330_new_allowance_reserved,@g7e741330_new_challenge_id,@g7e741330_new_delegation_id,@g7e741330_new_delegation_scope_digest,@g7e741330_new_delegation_scope_json,@g7e741330_new_invocation_id,@g7e741330_new_job_id,@g7e741330_new_run_id,@g7e741330_new_state,@g7e741330_new_state_changed_at,@g7e741330_new_terminal_at,@g7e741330_new_terminal_reason;
 WHILE @@FETCH_STATUS=0 BEGIN



    SELECT @g7e741330_valid=COUNT(*) WHERE
        REGEXP_LIKE(@g7e741330_new_delegation_scope_digest, '^sha256:[0-9a-f]{64}$', 'c')
        AND ((CASE ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='object' AND (CASE ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'delegation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'delegation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'delegation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g7e741330_new_delegation_id AND (CASE ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'challenge_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'challenge_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'challenge_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g7e741330_new_challenge_id AND (CASE ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g7e741330_new_invocation_id AND (CASE ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'job_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'job_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'job_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g7e741330_new_job_id AND (CASE ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'run_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'run_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'run_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g7e741330_new_run_id AND ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'schema_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' AND (([__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'schema_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 IN ('computer.execute.run_delegation_scope.v1','computer.execute.remote_channel.run_scope.v1') AND (CASE ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'schema_version') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'schema_version') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='number' AND ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'schema_version') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'schema_version',N'2'))=1 AND (CASE ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'concurrency') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'concurrency') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='number' AND ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'concurrency') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'concurrency',N'2'))=1 AND (CASE ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'allowance_total') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'allowance_total') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='number' AND ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'allowance_total') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'allowance_total',N'2')) >= 1 AND ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'allowance_total') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'allowance_total',N'2')) <= 9007199254740991 AND (CASE ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'predicate_count') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'predicate_count') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='number' AND ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'predicate_count') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'predicate_count',N'2')) >= 1 AND ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'predicate_count') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'predicate_count',N'2')) <= 16 AND (CASE ((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'consumed_at') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g7e741330_new_delegation_scope_json,N'$',N'consumed_at') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'consumed_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 <= @g7e741330_new_state_changed_at)
        AND (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'allowance_total',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)))
            =ROUND((TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'allowance_total',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))),0,1)
        AND (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'predicate_count',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)))
            =ROUND((TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'predicate_count',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))),0,1);
    IF @g7e741330_valid<>1 BEGIN THROW 50016,'Delegation scope projection is inconsistent',1; END;
    SELECT @g7e741330_allowance=(TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@g7e741330_new_delegation_scope_json,N'$',N'allowance_total',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))) ;
    IF @g7e741330_new_allowance_reserved>@g7e741330_allowance
        OR (@g7e741330_new_state IN ('active','expired') AND @g7e741330_new_allowance_reserved>=@g7e741330_allowance)
        OR (@g7e741330_new_state='exhausted' AND @g7e741330_new_allowance_reserved<>@g7e741330_allowance) BEGIN
        THROW 50016,'Delegation allowance is inconsistent',1;
    END;
    SELECT @g7e741330_valid=COUNT(*) WHERE
        (@g7e741330_new_state IN ('active','exhausted','expired','revoked') AND @g7e741330_new_terminal_at IS NULL AND @g7e741330_new_terminal_reason IS NULL)
        OR (@g7e741330_new_state='closed' AND @g7e741330_new_active_operation_id IS NULL AND @g7e741330_new_terminal_at=@g7e741330_new_state_changed_at
            AND @g7e741330_new_terminal_reason IN ('run_completed','run_failed','run_cancelled'))
        OR (@g7e741330_new_state='quarantined' AND @g7e741330_new_active_operation_id IS NOT NULL AND @g7e741330_new_terminal_at=@g7e741330_new_state_changed_at
            AND @g7e741330_new_terminal_reason='computer_outcome_unknown');
    IF @g7e741330_valid<>1 BEGIN THROW 50016,'Delegation terminal projection is inconsistent',1; END;
 g7e741330_continue:
 FETCH NEXT FROM g7e741330_rows INTO @g7e741330_new_active_operation_id,@g7e741330_new_allowance_reserved,@g7e741330_new_challenge_id,@g7e741330_new_delegation_id,@g7e741330_new_delegation_scope_digest,@g7e741330_new_delegation_scope_json,@g7e741330_new_invocation_id,@g7e741330_new_job_id,@g7e741330_new_run_id,@g7e741330_new_state,@g7e741330_new_state_changed_at,@g7e741330_new_terminal_at,@g7e741330_new_terminal_reason;
 END;
 CLOSE g7e741330_rows;
 DEALLOCATE g7e741330_rows;
-- sequential_delegation_guard_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[delegation_id])=CONVERT(varbinary(max),d.[delegation_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @gd6cc1d11_new_allowance_reserved BIGINT;
 DECLARE @gd6cc1d11_new_challenge_id nvarchar(36);
 DECLARE @gd6cc1d11_new_delegation_id nvarchar(36);
 DECLARE @gd6cc1d11_new_delegation_scope_digest nvarchar(71);
 DECLARE @gd6cc1d11_new_delegation_scope_json nvarchar(max);
 DECLARE @gd6cc1d11_new_invocation_id nvarchar(36);
 DECLARE @gd6cc1d11_new_job_id nvarchar(36);
 DECLARE @gd6cc1d11_new_revision BIGINT;
 DECLARE @gd6cc1d11_new_run_id nvarchar(36);
 DECLARE @gd6cc1d11_new_schema_id nvarchar(256);
 DECLARE @gd6cc1d11_new_schema_version TINYINT;
 DECLARE @gd6cc1d11_new_state_changed_at nvarchar(24);
 DECLARE @gd6cc1d11_old_allowance_reserved BIGINT;
 DECLARE @gd6cc1d11_old_challenge_id nvarchar(36);
 DECLARE @gd6cc1d11_old_delegation_id nvarchar(36);
 DECLARE @gd6cc1d11_old_delegation_scope_digest nvarchar(71);
 DECLARE @gd6cc1d11_old_delegation_scope_json nvarchar(max);
 DECLARE @gd6cc1d11_old_invocation_id nvarchar(36);
 DECLARE @gd6cc1d11_old_job_id nvarchar(36);
 DECLARE @gd6cc1d11_old_revision BIGINT;
 DECLARE @gd6cc1d11_old_run_id nvarchar(36);
 DECLARE @gd6cc1d11_old_schema_id nvarchar(256);
 DECLARE @gd6cc1d11_old_schema_version TINYINT;
 DECLARE @gd6cc1d11_old_state nvarchar(11);
 DECLARE @gd6cc1d11_old_state_changed_at nvarchar(24);
 DECLARE @gd6cc1d11_present BIGINT;
 DECLARE @gd6cc1d11_moved BIGINT;
 DECLARE gd6cc1d11_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[allowance_reserved],i.[challenge_id],i.[delegation_id],i.[delegation_scope_digest],i.[delegation_scope_json],i.[invocation_id],i.[job_id],i.[revision],i.[run_id],i.[schema_id],i.[schema_version],i.[state_changed_at],d.[allowance_reserved],d.[challenge_id],d.[delegation_id],d.[delegation_scope_digest],d.[delegation_scope_json],d.[invocation_id],d.[job_id],d.[revision],d.[run_id],d.[schema_id],d.[schema_version],d.[state],d.[state_changed_at] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[delegation_id])=CONVERT(varbinary(max),d.[delegation_id]);
 OPEN gd6cc1d11_rows;
 FETCH NEXT FROM gd6cc1d11_rows INTO @gd6cc1d11_new_allowance_reserved,@gd6cc1d11_new_challenge_id,@gd6cc1d11_new_delegation_id,@gd6cc1d11_new_delegation_scope_digest,@gd6cc1d11_new_delegation_scope_json,@gd6cc1d11_new_invocation_id,@gd6cc1d11_new_job_id,@gd6cc1d11_new_revision,@gd6cc1d11_new_run_id,@gd6cc1d11_new_schema_id,@gd6cc1d11_new_schema_version,@gd6cc1d11_new_state_changed_at,@gd6cc1d11_old_allowance_reserved,@gd6cc1d11_old_challenge_id,@gd6cc1d11_old_delegation_id,@gd6cc1d11_old_delegation_scope_digest,@gd6cc1d11_old_delegation_scope_json,@gd6cc1d11_old_invocation_id,@gd6cc1d11_old_job_id,@gd6cc1d11_old_revision,@gd6cc1d11_old_run_id,@gd6cc1d11_old_schema_id,@gd6cc1d11_old_schema_version,@gd6cc1d11_old_state,@gd6cc1d11_old_state_changed_at;
 WHILE @@FETCH_STATUS=0 BEGIN



    IF 1=0 BEGIN
        THROW 50017,'Delegation records are durable',1;
    END ELSE IF 1=1 BEGIN
        IF @gd6cc1d11_new_schema_id<>@gd6cc1d11_old_schema_id OR @gd6cc1d11_new_schema_version<>@gd6cc1d11_old_schema_version
            OR @gd6cc1d11_new_delegation_id<>@gd6cc1d11_old_delegation_id OR @gd6cc1d11_new_challenge_id<>@gd6cc1d11_old_challenge_id
            OR @gd6cc1d11_new_invocation_id<>@gd6cc1d11_old_invocation_id OR @gd6cc1d11_new_job_id<>@gd6cc1d11_old_job_id OR @gd6cc1d11_new_run_id<>@gd6cc1d11_old_run_id
            OR (CASE WHEN CONVERT(varbinary(max),@gd6cc1d11_new_delegation_scope_json)=CONVERT(varbinary(max),@gd6cc1d11_old_delegation_scope_json) THEN 0 WHEN @gd6cc1d11_new_delegation_scope_json IS NULL OR @gd6cc1d11_old_delegation_scope_json IS NULL THEN NULL ELSE 1 END)<>0
            OR @gd6cc1d11_new_delegation_scope_digest<>@gd6cc1d11_old_delegation_scope_digest
            OR @gd6cc1d11_old_state IN ('closed','quarantined') OR @gd6cc1d11_new_revision<>@gd6cc1d11_old_revision+1
            OR @gd6cc1d11_new_state_changed_at<@gd6cc1d11_old_state_changed_at OR @gd6cc1d11_new_allowance_reserved<@gd6cc1d11_old_allowance_reserved BEGIN
            THROW 50017,'Delegation mutation is incoherent',1;
        END;
    END ELSE BEGIN
        SELECT @gd6cc1d11_present=COUNT(*) FROM jobs j JOIN runs r ON r.job_id=j.id
        WHERE j.id=@gd6cc1d11_new_job_id AND r.id=@gd6cc1d11_new_run_id AND (CASE WHEN CONVERT(varbinary(max),j.job_type)=CONVERT(varbinary(max),N'agent.run.v1') THEN 0 WHEN j.job_type IS NULL OR 'agent.run.v1' IS NULL THEN NULL ELSE 1 END)=0
            AND j.state='running' AND r.state='running'
            AND (((CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'schema_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'schema_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)='agent.run.sequential.job_metadata.v1'
                AND (CASE WHEN ((CASE [__core__].core_json_type(@gd6cc1d11_new_delegation_scope_json,N'$',N'command_origin') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gd6cc1d11_new_delegation_scope_json,N'$',N'command_origin',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IN ('local.cli','local.http'))
                OR ((CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'schema_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'schema_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)='agent.run.remote_channel.job_metadata.v1'
                    AND (CASE WHEN ((CASE [__core__].core_json_type(@gd6cc1d11_new_delegation_scope_json,N'$',N'command_origin') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gd6cc1d11_new_delegation_scope_json,N'$',N'command_origin',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)='remote.channel'
                    AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$.initiator',N'actor_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$.initiator',N'actor_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=
                        (CASE WHEN ((CASE [__core__].core_json_type(@gd6cc1d11_new_delegation_scope_json,N'$',N'actor_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gd6cc1d11_new_delegation_scope_json,N'$',N'actor_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)
                    AND ([__core__].core_json_equal([__core__].core_json_fragment(j.payload_json,N'$.initiator',N'remote_channel'),[__core__].core_json_fragment(@gd6cc1d11_new_delegation_scope_json,N'$',N'remote_channel'))=1)))
            AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gd6cc1d11_new_invocation_id
            AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'delegation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'delegation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gd6cc1d11_new_delegation_id
            AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'delegation_scope_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'delegation_scope_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=@gd6cc1d11_new_delegation_scope_digest
            AND (CASE WHEN ((CASE [__core__].core_json_type(j.payload_json,N'$',N'plan_commitment') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(j.payload_json,N'$',N'plan_commitment',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)=
                (CASE WHEN ((CASE [__core__].core_json_type(@gd6cc1d11_new_delegation_scope_json,N'$',N'plan_commitment') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gd6cc1d11_new_delegation_scope_json,N'$',N'plan_commitment',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END);
        SELECT @gd6cc1d11_moved=COUNT(*) FROM moves WHERE run_id=@gd6cc1d11_new_run_id;
        IF @gd6cc1d11_present<>1 OR @gd6cc1d11_moved<>0 BEGIN
            THROW 50017,'Delegation requires its exact zero-Move lifecycle',1;
        END;
    END;
 gd6cc1d11_continue:
 FETCH NEXT FROM gd6cc1d11_rows INTO @gd6cc1d11_new_allowance_reserved,@gd6cc1d11_new_challenge_id,@gd6cc1d11_new_delegation_id,@gd6cc1d11_new_delegation_scope_digest,@gd6cc1d11_new_delegation_scope_json,@gd6cc1d11_new_invocation_id,@gd6cc1d11_new_job_id,@gd6cc1d11_new_revision,@gd6cc1d11_new_run_id,@gd6cc1d11_new_schema_id,@gd6cc1d11_new_schema_version,@gd6cc1d11_new_state_changed_at,@gd6cc1d11_old_allowance_reserved,@gd6cc1d11_old_challenge_id,@gd6cc1d11_old_delegation_id,@gd6cc1d11_old_delegation_scope_digest,@gd6cc1d11_old_delegation_scope_json,@gd6cc1d11_old_invocation_id,@gd6cc1d11_old_job_id,@gd6cc1d11_old_revision,@gd6cc1d11_old_run_id,@gd6cc1d11_old_schema_id,@gd6cc1d11_old_schema_version,@gd6cc1d11_old_state,@gd6cc1d11_old_state_changed_at;
 END;
 CLOSE gd6cc1d11_rows;
 DEALLOCATE gd6cc1d11_rows;
UPDATE target SET [schema_id]=i.[schema_id],[schema_version]=i.[schema_version],[challenge_id]=i.[challenge_id],[invocation_id]=i.[invocation_id],[job_id]=i.[job_id],[run_id]=i.[run_id],[delegation_scope_json]=i.[delegation_scope_json],[delegation_scope_digest]=i.[delegation_scope_digest],[state]=i.[state],[revision]=i.[revision],[allowance_reserved]=i.[allowance_reserved],[next_allowance_ordinal]=i.[next_allowance_ordinal],[active_operation_id]=i.[active_operation_id],[state_changed_at]=i.[state_changed_at],[terminal_at]=i.[terminal_at],[terminal_reason]=i.[terminal_reason] FROM agent_run_sequential_delegations target JOIN inserted i ON CONVERT(varbinary(max),target.[delegation_id])=CONVERT(varbinary(max),i.[delegation_id]);
END
/
CREATE TRIGGER moves_after_insert ON moves AFTER INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_move_prefix_update_ins
 SET NOCOUNT ON;
DECLARE @g55e31309_new_id nvarchar(36);
 DECLARE @g55e31309_new_run_id nvarchar(36);
 DECLARE @g55e31309_new_state nvarchar(9);
 DECLARE g55e31309_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[id],i.[run_id],i.[state] FROM inserted i;
 OPEN g55e31309_rows;
 FETCH NEXT FROM g55e31309_rows INTO @g55e31309_new_id,@g55e31309_new_run_id,@g55e31309_new_state;
 WHILE @@FETCH_STATUS=0 BEGIN
IF 1=1 BEGIN
        UPDATE agent_run_sequential_move_prefixes SET move_count=move_count+1,last_move_id=@g55e31309_new_id,last_move_state=@g55e31309_new_state
            WHERE run_id=@g55e31309_new_run_id;
    END ELSE BEGIN
        UPDATE agent_run_sequential_move_prefixes SET last_move_state=@g55e31309_new_state
            WHERE run_id=@g55e31309_new_run_id AND last_move_id=@g55e31309_new_id;
    END;
 g55e31309_continue:
 FETCH NEXT FROM g55e31309_rows INTO @g55e31309_new_id,@g55e31309_new_run_id,@g55e31309_new_state;
 END;
 CLOSE g55e31309_rows;
 DEALLOCATE g55e31309_rows;

END
/
CREATE TRIGGER moves_after_update ON moves AFTER UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_move_prefix_update_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g8d141f82_new_id nvarchar(36);
 DECLARE @g8d141f82_new_run_id nvarchar(36);
 DECLARE @g8d141f82_new_state nvarchar(9);
 DECLARE @g8d141f82_old_state nvarchar(9);
 DECLARE g8d141f82_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[id],i.[run_id],i.[state],d.[state] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id]);
 OPEN g8d141f82_rows;
 FETCH NEXT FROM g8d141f82_rows INTO @g8d141f82_new_id,@g8d141f82_new_run_id,@g8d141f82_new_state,@g8d141f82_old_state;
 WHILE @@FETCH_STATUS=0 BEGIN
IF NOT ((CONVERT(varbinary(max),@g8d141f82_new_state)=CONVERT(varbinary(max),@g8d141f82_old_state) OR (@g8d141f82_new_state IS NULL AND @g8d141f82_old_state IS NULL))) BEGIN
IF 1=0 BEGIN
        UPDATE agent_run_sequential_move_prefixes SET move_count=move_count+1,last_move_id=@g8d141f82_new_id,last_move_state=@g8d141f82_new_state
            WHERE run_id=@g8d141f82_new_run_id;
    END ELSE BEGIN
        UPDATE agent_run_sequential_move_prefixes SET last_move_state=@g8d141f82_new_state
            WHERE run_id=@g8d141f82_new_run_id AND last_move_id=@g8d141f82_new_id;
    END;
END;
 g8d141f82_continue:
 FETCH NEXT FROM g8d141f82_rows INTO @g8d141f82_new_id,@g8d141f82_new_run_id,@g8d141f82_new_state,@g8d141f82_old_state;
 END;
 CLOSE g8d141f82_rows;
 DEALLOCATE g8d141f82_rows;

END
/
CREATE TRIGGER moves_before_delete ON moves INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_move_guard_del
 SET NOCOUNT ON;
DECLARE @g9b56fe31_old_id nvarchar(36);
 DECLARE @g9b56fe31_old_move_type nvarchar(max);
 DECLARE @g9b56fe31_old_payload_json nvarchar(max);
 DECLARE @g9b56fe31_old_run_id nvarchar(36);
 DECLARE @g9b56fe31_old_sequence BIGINT;
 DECLARE @g9b56fe31_old_state nvarchar(9);
 DECLARE @g9b56fe31_matched BIGINT;
 DECLARE @g9b56fe31_target_count BIGINT;
 DECLARE @g9b56fe31_prefix_move_count BIGINT;
 DECLARE @g9b56fe31_prefix_last_move_state nvarchar(16);
 DECLARE @g9b56fe31_prefix_last_move_id nvarchar(36);
 DECLARE g9b56fe31_rows CURSOR LOCAL FAST_FORWARD FOR SELECT d.[id],d.[move_type],d.[payload_json],d.[run_id],d.[sequence],d.[state] FROM deleted d;
 OPEN g9b56fe31_rows;
 FETCH NEXT FROM g9b56fe31_rows INTO @g9b56fe31_old_id,@g9b56fe31_old_move_type,@g9b56fe31_old_payload_json,@g9b56fe31_old_run_id,@g9b56fe31_old_sequence,@g9b56fe31_old_state;
 WHILE @@FETCH_STATUS=0 BEGIN






    SELECT @g9b56fe31_matched=COUNT(*),@g9b56fe31_prefix_move_count=MAX(move_count),@g9b56fe31_prefix_last_move_state=MAX(last_move_state),@g9b56fe31_prefix_last_move_id=MAX(last_move_id) FROM agent_run_sequential_move_prefixes WHERE run_id=CASE WHEN 1=0 THEN @g9b56fe31_old_run_id ELSE @g9b56fe31_old_run_id END;
    IF @g9b56fe31_matched=0 BEGIN
        IF 1=0 AND @g9b56fe31_old_run_id<>@g9b56fe31_old_run_id BEGIN
            SELECT @g9b56fe31_target_count=COUNT(*) FROM agent_run_sequential_move_prefixes WHERE run_id=@g9b56fe31_old_run_id;
            IF @g9b56fe31_target_count<>0 BEGIN THROW 50018,'Sequential Move identity is immutable',1; END;
        END;
    END ELSE BEGIN
        IF 1=1 BEGIN THROW 50018,'Sequential Moves are durable',1; END;
        IF 1=0 BEGIN
            IF @g9b56fe31_old_sequence<>@g9b56fe31_prefix_move_count+1 OR @g9b56fe31_old_state<>'pending'
                OR (@g9b56fe31_prefix_move_count>0 AND @g9b56fe31_prefix_last_move_state<>'completed') BEGIN
                THROW 50018,'Sequential Move does not extend the completed prefix',1;
            END;
        END ELSE BEGIN
            IF @g9b56fe31_old_id<>@g9b56fe31_old_id OR @g9b56fe31_old_run_id<>@g9b56fe31_old_run_id OR @g9b56fe31_old_sequence<>@g9b56fe31_old_sequence
                OR (CASE WHEN CONVERT(varbinary(max),@g9b56fe31_old_move_type)=CONVERT(varbinary(max),@g9b56fe31_old_move_type) THEN 0 WHEN @g9b56fe31_old_move_type IS NULL OR @g9b56fe31_old_move_type IS NULL THEN NULL ELSE 1 END)<>0
                OR (CASE WHEN CONVERT(varbinary(max),@g9b56fe31_old_payload_json)=CONVERT(varbinary(max),@g9b56fe31_old_payload_json) THEN 0 WHEN @g9b56fe31_old_payload_json IS NULL OR @g9b56fe31_old_payload_json IS NULL THEN NULL ELSE 1 END)<>0 BEGIN
                THROW 50018,'Sequential Move identity is immutable',1;
            END;
            IF @g9b56fe31_prefix_last_move_id<>@g9b56fe31_old_id OR @g9b56fe31_prefix_last_move_state<>@g9b56fe31_old_state
                OR NOT ((@g9b56fe31_old_state='pending' AND @g9b56fe31_old_state='running')
                    OR (@g9b56fe31_old_state='running' AND @g9b56fe31_old_state IN ('completed','failed'))) BEGIN
                THROW 50018,'Sequential Move transition is not the live tail',1;
            END;
        END;
    END;
 g9b56fe31_continue:
 FETCH NEXT FROM g9b56fe31_rows INTO @g9b56fe31_old_id,@g9b56fe31_old_move_type,@g9b56fe31_old_payload_json,@g9b56fe31_old_run_id,@g9b56fe31_old_sequence,@g9b56fe31_old_state;
 END;
 CLOSE g9b56fe31_rows;
 DEALLOCATE g9b56fe31_rows;
DELETE target FROM moves target JOIN deleted d ON CONVERT(varbinary(max),target.[id])=CONVERT(varbinary(max),d.[id]);
END
/
CREATE TRIGGER moves_before_insert ON moves INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_move_guard_ins
 SET NOCOUNT ON;
DECLARE @gc571f4a0_new_id nvarchar(36);
 DECLARE @gc571f4a0_new_move_type nvarchar(max);
 DECLARE @gc571f4a0_new_payload_json nvarchar(max);
 DECLARE @gc571f4a0_new_run_id nvarchar(36);
 DECLARE @gc571f4a0_new_sequence BIGINT;
 DECLARE @gc571f4a0_new_state nvarchar(9);
 DECLARE @gc571f4a0_matched BIGINT;
 DECLARE @gc571f4a0_target_count BIGINT;
 DECLARE @gc571f4a0_prefix_move_count BIGINT;
 DECLARE @gc571f4a0_prefix_last_move_state nvarchar(16);
 DECLARE @gc571f4a0_prefix_last_move_id nvarchar(36);
 DECLARE gc571f4a0_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[id],i.[move_type],i.[payload_json],i.[run_id],i.[sequence],i.[state] FROM inserted i;
 OPEN gc571f4a0_rows;
 FETCH NEXT FROM gc571f4a0_rows INTO @gc571f4a0_new_id,@gc571f4a0_new_move_type,@gc571f4a0_new_payload_json,@gc571f4a0_new_run_id,@gc571f4a0_new_sequence,@gc571f4a0_new_state;
 WHILE @@FETCH_STATUS=0 BEGIN






    SELECT @gc571f4a0_matched=COUNT(*),@gc571f4a0_prefix_move_count=MAX(move_count),@gc571f4a0_prefix_last_move_state=MAX(last_move_state),@gc571f4a0_prefix_last_move_id=MAX(last_move_id) FROM agent_run_sequential_move_prefixes WHERE run_id=CASE WHEN 1=1 THEN @gc571f4a0_new_run_id ELSE @gc571f4a0_new_run_id END;
    IF @gc571f4a0_matched=0 BEGIN
        IF 1=0 AND @gc571f4a0_new_run_id<>@gc571f4a0_new_run_id BEGIN
            SELECT @gc571f4a0_target_count=COUNT(*) FROM agent_run_sequential_move_prefixes WHERE run_id=@gc571f4a0_new_run_id;
            IF @gc571f4a0_target_count<>0 BEGIN THROW 50018,'Sequential Move identity is immutable',1; END;
        END;
    END ELSE BEGIN
        IF 1=0 BEGIN THROW 50018,'Sequential Moves are durable',1; END;
        IF 1=1 BEGIN
            IF @gc571f4a0_new_sequence<>@gc571f4a0_prefix_move_count+1 OR @gc571f4a0_new_state<>'pending'
                OR (@gc571f4a0_prefix_move_count>0 AND @gc571f4a0_prefix_last_move_state<>'completed') BEGIN
                THROW 50018,'Sequential Move does not extend the completed prefix',1;
            END;
        END ELSE BEGIN
            IF @gc571f4a0_new_id<>@gc571f4a0_new_id OR @gc571f4a0_new_run_id<>@gc571f4a0_new_run_id OR @gc571f4a0_new_sequence<>@gc571f4a0_new_sequence
                OR (CASE WHEN CONVERT(varbinary(max),@gc571f4a0_new_move_type)=CONVERT(varbinary(max),@gc571f4a0_new_move_type) THEN 0 WHEN @gc571f4a0_new_move_type IS NULL OR @gc571f4a0_new_move_type IS NULL THEN NULL ELSE 1 END)<>0
                OR (CASE WHEN CONVERT(varbinary(max),@gc571f4a0_new_payload_json)=CONVERT(varbinary(max),@gc571f4a0_new_payload_json) THEN 0 WHEN @gc571f4a0_new_payload_json IS NULL OR @gc571f4a0_new_payload_json IS NULL THEN NULL ELSE 1 END)<>0 BEGIN
                THROW 50018,'Sequential Move identity is immutable',1;
            END;
            IF @gc571f4a0_prefix_last_move_id<>@gc571f4a0_new_id OR @gc571f4a0_prefix_last_move_state<>@gc571f4a0_new_state
                OR NOT ((@gc571f4a0_new_state='pending' AND @gc571f4a0_new_state='running')
                    OR (@gc571f4a0_new_state='running' AND @gc571f4a0_new_state IN ('completed','failed'))) BEGIN
                THROW 50018,'Sequential Move transition is not the live tail',1;
            END;
        END;
    END;
 gc571f4a0_continue:
 FETCH NEXT FROM gc571f4a0_rows INTO @gc571f4a0_new_id,@gc571f4a0_new_move_type,@gc571f4a0_new_payload_json,@gc571f4a0_new_run_id,@gc571f4a0_new_sequence,@gc571f4a0_new_state;
 END;
 CLOSE gc571f4a0_rows;
 DEALLOCATE gc571f4a0_rows;
INSERT INTO moves ([id],[run_id],[sequence],[move_type],[state],[payload_json],[created_at],[updated_at]) SELECT [id],[run_id],[sequence],[move_type],[state],[payload_json],[created_at],[updated_at] FROM inserted;
END
/
CREATE TRIGGER moves_before_update ON moves INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_move_guard_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g83ddc267_new_id nvarchar(36);
 DECLARE @g83ddc267_new_move_type nvarchar(max);
 DECLARE @g83ddc267_new_payload_json nvarchar(max);
 DECLARE @g83ddc267_new_run_id nvarchar(36);
 DECLARE @g83ddc267_new_sequence BIGINT;
 DECLARE @g83ddc267_new_state nvarchar(9);
 DECLARE @g83ddc267_old_id nvarchar(36);
 DECLARE @g83ddc267_old_move_type nvarchar(max);
 DECLARE @g83ddc267_old_payload_json nvarchar(max);
 DECLARE @g83ddc267_old_run_id nvarchar(36);
 DECLARE @g83ddc267_old_sequence BIGINT;
 DECLARE @g83ddc267_old_state nvarchar(9);
 DECLARE @g83ddc267_matched BIGINT;
 DECLARE @g83ddc267_target_count BIGINT;
 DECLARE @g83ddc267_prefix_move_count BIGINT;
 DECLARE @g83ddc267_prefix_last_move_state nvarchar(16);
 DECLARE @g83ddc267_prefix_last_move_id nvarchar(36);
 DECLARE g83ddc267_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[id],i.[move_type],i.[payload_json],i.[run_id],i.[sequence],i.[state],d.[id],d.[move_type],d.[payload_json],d.[run_id],d.[sequence],d.[state] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id]);
 OPEN g83ddc267_rows;
 FETCH NEXT FROM g83ddc267_rows INTO @g83ddc267_new_id,@g83ddc267_new_move_type,@g83ddc267_new_payload_json,@g83ddc267_new_run_id,@g83ddc267_new_sequence,@g83ddc267_new_state,@g83ddc267_old_id,@g83ddc267_old_move_type,@g83ddc267_old_payload_json,@g83ddc267_old_run_id,@g83ddc267_old_sequence,@g83ddc267_old_state;
 WHILE @@FETCH_STATUS=0 BEGIN






    SELECT @g83ddc267_matched=COUNT(*),@g83ddc267_prefix_move_count=MAX(move_count),@g83ddc267_prefix_last_move_state=MAX(last_move_state),@g83ddc267_prefix_last_move_id=MAX(last_move_id) FROM agent_run_sequential_move_prefixes WHERE run_id=CASE WHEN 1=0 THEN @g83ddc267_new_run_id ELSE @g83ddc267_old_run_id END;
    IF @g83ddc267_matched=0 BEGIN
        IF 1=1 AND @g83ddc267_new_run_id<>@g83ddc267_old_run_id BEGIN
            SELECT @g83ddc267_target_count=COUNT(*) FROM agent_run_sequential_move_prefixes WHERE run_id=@g83ddc267_new_run_id;
            IF @g83ddc267_target_count<>0 BEGIN THROW 50018,'Sequential Move identity is immutable',1; END;
        END;
    END ELSE BEGIN
        IF 1=0 BEGIN THROW 50018,'Sequential Moves are durable',1; END;
        IF 1=0 BEGIN
            IF @g83ddc267_new_sequence<>@g83ddc267_prefix_move_count+1 OR @g83ddc267_new_state<>'pending'
                OR (@g83ddc267_prefix_move_count>0 AND @g83ddc267_prefix_last_move_state<>'completed') BEGIN
                THROW 50018,'Sequential Move does not extend the completed prefix',1;
            END;
        END ELSE BEGIN
            IF @g83ddc267_new_id<>@g83ddc267_old_id OR @g83ddc267_new_run_id<>@g83ddc267_old_run_id OR @g83ddc267_new_sequence<>@g83ddc267_old_sequence
                OR (CASE WHEN CONVERT(varbinary(max),@g83ddc267_new_move_type)=CONVERT(varbinary(max),@g83ddc267_old_move_type) THEN 0 WHEN @g83ddc267_new_move_type IS NULL OR @g83ddc267_old_move_type IS NULL THEN NULL ELSE 1 END)<>0
                OR (CASE WHEN CONVERT(varbinary(max),@g83ddc267_new_payload_json)=CONVERT(varbinary(max),@g83ddc267_old_payload_json) THEN 0 WHEN @g83ddc267_new_payload_json IS NULL OR @g83ddc267_old_payload_json IS NULL THEN NULL ELSE 1 END)<>0 BEGIN
                THROW 50018,'Sequential Move identity is immutable',1;
            END;
            IF @g83ddc267_prefix_last_move_id<>@g83ddc267_old_id OR @g83ddc267_prefix_last_move_state<>@g83ddc267_old_state
                OR NOT ((@g83ddc267_old_state='pending' AND @g83ddc267_new_state='running')
                    OR (@g83ddc267_old_state='running' AND @g83ddc267_new_state IN ('completed','failed'))) BEGIN
                THROW 50018,'Sequential Move transition is not the live tail',1;
            END;
        END;
    END;
 g83ddc267_continue:
 FETCH NEXT FROM g83ddc267_rows INTO @g83ddc267_new_id,@g83ddc267_new_move_type,@g83ddc267_new_payload_json,@g83ddc267_new_run_id,@g83ddc267_new_sequence,@g83ddc267_new_state,@g83ddc267_old_id,@g83ddc267_old_move_type,@g83ddc267_old_payload_json,@g83ddc267_old_run_id,@g83ddc267_old_sequence,@g83ddc267_old_state;
 END;
 CLOSE g83ddc267_rows;
 DEALLOCATE g83ddc267_rows;
UPDATE target SET [run_id]=i.[run_id],[sequence]=i.[sequence],[move_type]=i.[move_type],[state]=i.[state],[payload_json]=i.[payload_json],[created_at]=i.[created_at],[updated_at]=i.[updated_at] FROM moves target JOIN inserted i ON CONVERT(varbinary(max),target.[id])=CONVERT(varbinary(max),i.[id]);
END
/
CREATE TRIGGER agent_run_sequential_computer_operation_approvals_before_insert ON agent_run_sequential_computer_operation_approvals INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_computer_approval_shape_ins
 SET NOCOUNT ON;
DECLARE @g29ba0b38_new_remote_channel_json nvarchar(max);
 DECLARE @g29ba0b38_valid BIGINT;
 DECLARE g29ba0b38_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[remote_channel_json] FROM inserted i;
 OPEN g29ba0b38_rows;
 FETCH NEXT FROM g29ba0b38_rows INTO @g29ba0b38_new_remote_channel_json;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF @g29ba0b38_new_remote_channel_json IS NOT NULL BEGIN
        SELECT @g29ba0b38_valid=COUNT(*) WHERE ((CASE ((CASE [__core__].core_json_type(@g29ba0b38_new_remote_channel_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g29ba0b38_new_remote_channel_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='object');
        IF @g29ba0b38_valid<>1 BEGIN THROW 50022,'Computer approval channel projection is invalid',1; END;
    END;
 g29ba0b38_continue:
 FETCH NEXT FROM g29ba0b38_rows INTO @g29ba0b38_new_remote_channel_json;
 END;
 CLOSE g29ba0b38_rows;
 DEALLOCATE g29ba0b38_rows;
INSERT INTO agent_run_sequential_computer_operation_approvals ([schema_id],[schema_version],[approval_id],[invocation_id],[job_id],[run_id],[delegation_id],[worker_generation_id],[callback_ordinal],[predicate_ordinal],[expected_delegation_revision],[operation_id],[prospective_allowance_ordinal],[operation_request_commitment],[approval_plan_commitment],[fingerprint],[presenter_session_id],[presenter_nonce],[presenter_id],[approval_method],[state],[issued_at],[expires_at],[state_changed_at],[approved_at],[consumed_at],[invalidation_code],[remote_channel_json],[presenter_decision_proof_digest]) SELECT [schema_id],[schema_version],[approval_id],[invocation_id],[job_id],[run_id],[delegation_id],[worker_generation_id],[callback_ordinal],[predicate_ordinal],[expected_delegation_revision],[operation_id],[prospective_allowance_ordinal],[operation_request_commitment],[approval_plan_commitment],[fingerprint],[presenter_session_id],[presenter_nonce],[presenter_id],[approval_method],[state],[issued_at],[expires_at],[state_changed_at],[approved_at],[consumed_at],[invalidation_code],[remote_channel_json],[presenter_decision_proof_digest] FROM inserted;
END
/
CREATE TRIGGER agent_run_sequential_computer_operation_approvals_before_update ON agent_run_sequential_computer_operation_approvals INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_computer_approval_shape_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[approval_id])=CONVERT(varbinary(max),d.[approval_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g452ad5aa_new_remote_channel_json nvarchar(max);
 DECLARE @g452ad5aa_valid BIGINT;
 DECLARE g452ad5aa_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[remote_channel_json] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[approval_id])=CONVERT(varbinary(max),d.[approval_id]);
 OPEN g452ad5aa_rows;
 FETCH NEXT FROM g452ad5aa_rows INTO @g452ad5aa_new_remote_channel_json;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF @g452ad5aa_new_remote_channel_json IS NOT NULL BEGIN
        SELECT @g452ad5aa_valid=COUNT(*) WHERE ((CASE ((CASE [__core__].core_json_type(@g452ad5aa_new_remote_channel_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g452ad5aa_new_remote_channel_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='object');
        IF @g452ad5aa_valid<>1 BEGIN THROW 50022,'Computer approval channel projection is invalid',1; END;
    END;
 g452ad5aa_continue:
 FETCH NEXT FROM g452ad5aa_rows INTO @g452ad5aa_new_remote_channel_json;
 END;
 CLOSE g452ad5aa_rows;
 DEALLOCATE g452ad5aa_rows;
UPDATE target SET [schema_id]=i.[schema_id],[schema_version]=i.[schema_version],[invocation_id]=i.[invocation_id],[job_id]=i.[job_id],[run_id]=i.[run_id],[delegation_id]=i.[delegation_id],[worker_generation_id]=i.[worker_generation_id],[callback_ordinal]=i.[callback_ordinal],[predicate_ordinal]=i.[predicate_ordinal],[expected_delegation_revision]=i.[expected_delegation_revision],[operation_id]=i.[operation_id],[prospective_allowance_ordinal]=i.[prospective_allowance_ordinal],[operation_request_commitment]=i.[operation_request_commitment],[approval_plan_commitment]=i.[approval_plan_commitment],[fingerprint]=i.[fingerprint],[presenter_session_id]=i.[presenter_session_id],[presenter_nonce]=i.[presenter_nonce],[presenter_id]=i.[presenter_id],[approval_method]=i.[approval_method],[state]=i.[state],[issued_at]=i.[issued_at],[expires_at]=i.[expires_at],[state_changed_at]=i.[state_changed_at],[approved_at]=i.[approved_at],[consumed_at]=i.[consumed_at],[invalidation_code]=i.[invalidation_code],[remote_channel_json]=i.[remote_channel_json],[presenter_decision_proof_digest]=i.[presenter_decision_proof_digest] FROM agent_run_sequential_computer_operation_approvals target JOIN inserted i ON CONVERT(varbinary(max),target.[approval_id])=CONVERT(varbinary(max),i.[approval_id]);
END
/
CREATE TRIGGER agent_tool_operation_approvals_before_insert ON agent_tool_operation_approvals INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- tool_approval_projection_ins
 SET NOCOUNT ON;
DECLARE @gb077bc1d_new_approval_id nvarchar(36);
 DECLARE @gb077bc1d_new_record_json nvarchar(max);
 DECLARE @gb077bc1d_new_revision TINYINT;
 DECLARE @gb077bc1d_new_run_id nvarchar(36);
 DECLARE @gb077bc1d_new_source_model_move_id nvarchar(36);
 DECLARE @gb077bc1d_new_state nvarchar(11);
 DECLARE @gb077bc1d_valid BIGINT;
 DECLARE gb077bc1d_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[approval_id],i.[record_json],i.[revision],i.[run_id],i.[source_model_move_id],i.[state] FROM inserted i;
 OPEN gb077bc1d_rows;
 FETCH NEXT FROM gb077bc1d_rows INTO @gb077bc1d_new_approval_id,@gb077bc1d_new_record_json,@gb077bc1d_new_revision,@gb077bc1d_new_run_id,@gb077bc1d_new_source_model_move_id,@gb077bc1d_new_state;
 WHILE @@FETCH_STATUS=0 BEGIN


    SELECT @gb077bc1d_valid=COUNT(*) WHERE ((CASE ((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='object' AND (CASE ((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'schema_version') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'schema_version') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='number' AND ((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'schema_version') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@gb077bc1d_new_record_json,N'$',N'schema_version',N'2'))=1 AND ((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'schema_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' AND (([__core__].core_json_scalar(@gb077bc1d_new_record_json,N'$',N'schema_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 IN ('agent.run.tool_operation_approval.v1','agent.run.tool_delegated_operation_approval.v1','agent.run.tool_remembered_operation_approval.v1','agent.run.remote_tool_operation_approval.v1','agent.run.typed_tool_remembered_operation_approval.v1') AND (CASE ((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'approval_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'approval_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gb077bc1d_new_record_json,N'$',N'approval_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gb077bc1d_new_approval_id AND (CASE ((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'run_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'run_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gb077bc1d_new_record_json,N'$',N'run_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gb077bc1d_new_run_id AND (CASE ((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'source_model_move_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'source_model_move_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gb077bc1d_new_record_json,N'$',N'source_model_move_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gb077bc1d_new_source_model_move_id AND (CASE ((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'state') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'state') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gb077bc1d_new_record_json,N'$',N'state',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gb077bc1d_new_state AND (CASE ((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'revision') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gb077bc1d_new_record_json,N'$',N'revision') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='number' AND (([__core__].core_json_scalar(@gb077bc1d_new_record_json,N'$',N'revision',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gb077bc1d_new_revision);
    IF @gb077bc1d_valid<>1 BEGIN THROW 50015,'Tool approval projection is inconsistent',1; END;
 gb077bc1d_continue:
 FETCH NEXT FROM gb077bc1d_rows INTO @gb077bc1d_new_approval_id,@gb077bc1d_new_record_json,@gb077bc1d_new_revision,@gb077bc1d_new_run_id,@gb077bc1d_new_source_model_move_id,@gb077bc1d_new_state;
 END;
 CLOSE gb077bc1d_rows;
 DEALLOCATE gb077bc1d_rows;
INSERT INTO agent_tool_operation_approvals ([approval_id],[run_id],[source_model_move_id],[state],[revision],[record_digest],[record_json],[source_event_id]) SELECT [approval_id],[run_id],[source_model_move_id],[state],[revision],[record_digest],[record_json],[source_event_id] FROM inserted;
END
/
CREATE TRIGGER agent_tool_operation_approvals_before_update ON agent_tool_operation_approvals INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- tool_approval_projection_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[approval_id])=CONVERT(varbinary(max),d.[approval_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @gacfec165_new_approval_id nvarchar(36);
 DECLARE @gacfec165_new_record_json nvarchar(max);
 DECLARE @gacfec165_new_revision TINYINT;
 DECLARE @gacfec165_new_run_id nvarchar(36);
 DECLARE @gacfec165_new_source_model_move_id nvarchar(36);
 DECLARE @gacfec165_new_state nvarchar(11);
 DECLARE @gacfec165_valid BIGINT;
 DECLARE gacfec165_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[approval_id],i.[record_json],i.[revision],i.[run_id],i.[source_model_move_id],i.[state] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[approval_id])=CONVERT(varbinary(max),d.[approval_id]);
 OPEN gacfec165_rows;
 FETCH NEXT FROM gacfec165_rows INTO @gacfec165_new_approval_id,@gacfec165_new_record_json,@gacfec165_new_revision,@gacfec165_new_run_id,@gacfec165_new_source_model_move_id,@gacfec165_new_state;
 WHILE @@FETCH_STATUS=0 BEGIN


    SELECT @gacfec165_valid=COUNT(*) WHERE ((CASE ((CASE [__core__].core_json_type(@gacfec165_new_record_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gacfec165_new_record_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='object' AND (CASE ((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'schema_version') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'schema_version') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='number' AND ((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'schema_version') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) IN ('INTEGER','float','DECIMAL') AND TRY_CONVERT(decimal(38,10),[__core__].core_json_scalar(@gacfec165_new_record_json,N'$',N'schema_version',N'2'))=1 AND ((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'schema_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' AND (([__core__].core_json_scalar(@gacfec165_new_record_json,N'$',N'schema_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 IN ('agent.run.tool_operation_approval.v1','agent.run.tool_delegated_operation_approval.v1','agent.run.tool_remembered_operation_approval.v1','agent.run.remote_tool_operation_approval.v1','agent.run.typed_tool_remembered_operation_approval.v1') AND (CASE ((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'approval_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'approval_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gacfec165_new_record_json,N'$',N'approval_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gacfec165_new_approval_id AND (CASE ((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'run_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'run_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gacfec165_new_record_json,N'$',N'run_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gacfec165_new_run_id AND (CASE ((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'source_model_move_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'source_model_move_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gacfec165_new_record_json,N'$',N'source_model_move_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gacfec165_new_source_model_move_id AND (CASE ((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'state') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'state') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(@gacfec165_new_record_json,N'$',N'state',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gacfec165_new_state AND (CASE ((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'revision') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gacfec165_new_record_json,N'$',N'revision') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='number' AND (([__core__].core_json_scalar(@gacfec165_new_record_json,N'$',N'revision',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @gacfec165_new_revision);
    IF @gacfec165_valid<>1 BEGIN THROW 50015,'Tool approval projection is inconsistent',1; END;
 gacfec165_continue:
 FETCH NEXT FROM gacfec165_rows INTO @gacfec165_new_approval_id,@gacfec165_new_record_json,@gacfec165_new_revision,@gacfec165_new_run_id,@gacfec165_new_source_model_move_id,@gacfec165_new_state;
 END;
 CLOSE gacfec165_rows;
 DEALLOCATE gacfec165_rows;
UPDATE target SET [run_id]=i.[run_id],[source_model_move_id]=i.[source_model_move_id],[state]=i.[state],[revision]=i.[revision],[record_digest]=i.[record_digest],[record_json]=i.[record_json],[source_event_id]=i.[source_event_id] FROM agent_tool_operation_approvals target JOIN inserted i ON CONVERT(varbinary(max),target.[approval_id])=CONVERT(varbinary(max),i.[approval_id]);
END
/
