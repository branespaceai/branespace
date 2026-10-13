CREATE TRIGGER managed_migration_steps_before_delete ON managed_migration_steps INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- managed_steps_immutable_del
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
THROW 50033,'Managed migration history is append only',1;
DELETE target FROM managed_migration_steps target JOIN deleted d ON CONVERT(varbinary(max),target.[revision])=CONVERT(varbinary(max),d.[revision]);
END
/
