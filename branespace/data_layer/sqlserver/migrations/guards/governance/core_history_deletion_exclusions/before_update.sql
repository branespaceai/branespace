CREATE TRIGGER core_history_deletion_exclusions_before_update ON core_history_deletion_exclusions INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- core_exclusions_append_only_upd
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50006,'Core deletion exclusions are immutable',1;
UPDATE target SET [source_event_id]=i.[source_event_id],[payload_digest]=i.[payload_digest] FROM core_history_deletion_exclusions target JOIN inserted i ON CONVERT(varbinary(max),target.[history_id])=CONVERT(varbinary(max),i.[history_id]) AND CONVERT(varbinary(max),target.[conversation_id])=CONVERT(varbinary(max),i.[conversation_id]);
END
/
