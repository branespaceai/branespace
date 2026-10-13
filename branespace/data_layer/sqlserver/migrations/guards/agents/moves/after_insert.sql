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
