CREATE TRIGGER core_storage_history_receipts_before_delete ON core_storage_history_receipts INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- core_history_append_only_del
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
THROW 50005,'Core history receipts are immutable',1;
DELETE target FROM core_storage_history_receipts target JOIN deleted d ON CONVERT(varbinary(max),target.[receipt_id])=CONVERT(varbinary(max),d.[receipt_id]);
END
/
