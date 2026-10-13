CREATE TRIGGER managed_namespace_history_before_delete ON managed_namespace_history INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- managed_history_immutable_del
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
THROW 50033,'Managed namespace history is append only',1;
DELETE target FROM managed_namespace_history target JOIN deleted d ON CONVERT(varbinary(max),target.[revision])=CONVERT(varbinary(max),d.[revision]);
END
/
