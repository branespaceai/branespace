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
