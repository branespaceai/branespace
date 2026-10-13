CREATE TRIGGER core_storage_identity_before_delete ON core_storage_identity INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- core_identity_append_only_del
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
THROW 50004,'Core identity is immutable',1;
DELETE target FROM core_storage_identity target JOIN deleted d ON CONVERT(varbinary(max),target.[singleton])=CONVERT(varbinary(max),d.[singleton]);
END
/
