CREATE TRIGGER relation_participants_before_insert ON relation_participants INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- relation_participant_brane_ins
 SET NOCOUNT ON;
DECLARE @ga94e2841_new_target_id nvarchar(512);
 DECLARE @ga94e2841_new_target_type nvarchar(24);
 DECLARE @ga94e2841_present BIGINT;
 DECLARE ga94e2841_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[target_id],i.[target_type] FROM inserted i;
 OPEN ga94e2841_rows;
 FETCH NEXT FROM ga94e2841_rows INTO @ga94e2841_new_target_id,@ga94e2841_new_target_type;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF @ga94e2841_new_target_type = 'brane' BEGIN
        SELECT @ga94e2841_present=COUNT(*) FROM branes WHERE id = @ga94e2841_new_target_id;
        IF @ga94e2841_present != 1 BEGIN
            THROW 50003,'Brane participant target is unavailable',1;
        END;
    END;
 ga94e2841_continue:
 FETCH NEXT FROM ga94e2841_rows INTO @ga94e2841_new_target_id,@ga94e2841_new_target_type;
 END;
 CLOSE ga94e2841_rows;
 DEALLOCATE ga94e2841_rows;
INSERT INTO relation_participants ([relation_id],[position],[role],[target_type],[target_id]) SELECT [relation_id],[position],[role],[target_type],[target_id] FROM inserted;
END
/
