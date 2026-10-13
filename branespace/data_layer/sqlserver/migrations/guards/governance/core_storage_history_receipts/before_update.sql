CREATE TRIGGER core_storage_history_receipts_before_update ON core_storage_history_receipts INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- core_history_append_only_upd
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50005,'Core history receipts are immutable',1;
UPDATE target SET [kind]=i.[kind],[source_event_id]=i.[source_event_id],[payload_digest]=i.[payload_digest] FROM core_storage_history_receipts target JOIN inserted i ON CONVERT(varbinary(max),target.[receipt_id])=CONVERT(varbinary(max),i.[receipt_id]);
END
/
