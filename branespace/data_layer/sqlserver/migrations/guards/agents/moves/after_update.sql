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
