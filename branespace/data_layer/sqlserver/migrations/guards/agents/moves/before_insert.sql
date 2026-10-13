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
