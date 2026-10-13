CREATE TRIGGER relation_participants_before_update ON relation_participants INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- relation_participant_brane_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[relation_id])=CONVERT(varbinary(max),d.[relation_id]) AND CONVERT(varbinary(max),i.[position])=CONVERT(varbinary(max),d.[position])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g7443991a_new_target_id nvarchar(512);
 DECLARE @g7443991a_new_target_type nvarchar(24);
 DECLARE @g7443991a_present BIGINT;
 DECLARE g7443991a_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[target_id],i.[target_type] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[relation_id])=CONVERT(varbinary(max),d.[relation_id]) AND CONVERT(varbinary(max),i.[position])=CONVERT(varbinary(max),d.[position]);
 OPEN g7443991a_rows;
 FETCH NEXT FROM g7443991a_rows INTO @g7443991a_new_target_id,@g7443991a_new_target_type;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF @g7443991a_new_target_type = 'brane' BEGIN
        SELECT @g7443991a_present=COUNT(*) FROM branes WHERE id = @g7443991a_new_target_id;
        IF @g7443991a_present != 1 BEGIN
            THROW 50003,'Brane participant target is unavailable',1;
        END;
    END;
 g7443991a_continue:
 FETCH NEXT FROM g7443991a_rows INTO @g7443991a_new_target_id,@g7443991a_new_target_type;
 END;
 CLOSE g7443991a_rows;
 DEALLOCATE g7443991a_rows;
UPDATE target SET [role]=i.[role],[target_type]=i.[target_type],[target_id]=i.[target_id] FROM relation_participants target JOIN inserted i ON CONVERT(varbinary(max),target.[relation_id])=CONVERT(varbinary(max),i.[relation_id]) AND CONVERT(varbinary(max),target.[position])=CONVERT(varbinary(max),i.[position]);
END
/
