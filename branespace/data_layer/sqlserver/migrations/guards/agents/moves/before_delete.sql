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
