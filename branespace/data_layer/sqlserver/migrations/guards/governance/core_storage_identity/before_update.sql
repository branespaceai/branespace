CREATE TRIGGER core_storage_identity_before_update ON core_storage_identity INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- core_identity_append_only_upd
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50004,'Core identity is immutable',1;
UPDATE target SET [store_id]=i.[store_id],[history_id]=i.[history_id],[initialization_id]=i.[initialization_id],[bootstrap_digest]=i.[bootstrap_digest],[source_event_id]=i.[source_event_id] FROM core_storage_identity target JOIN inserted i ON CONVERT(varbinary(max),target.[singleton])=CONVERT(varbinary(max),i.[singleton]);
END
/
