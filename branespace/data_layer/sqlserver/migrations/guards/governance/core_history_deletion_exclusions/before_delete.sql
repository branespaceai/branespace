CREATE TRIGGER core_history_deletion_exclusions_before_delete ON core_history_deletion_exclusions INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- core_exclusions_append_only_del
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
THROW 50006,'Core deletion exclusions are immutable',1;
DELETE target FROM core_history_deletion_exclusions target JOIN deleted d ON CONVERT(varbinary(max),target.[history_id])=CONVERT(varbinary(max),d.[history_id]) AND CONVERT(varbinary(max),target.[conversation_id])=CONVERT(varbinary(max),d.[conversation_id]);
END
/
