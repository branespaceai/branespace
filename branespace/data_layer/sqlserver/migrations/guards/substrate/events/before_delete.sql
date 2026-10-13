CREATE TRIGGER events_before_delete ON events INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- events_append_only_del
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
THROW 50002,'Events are append-only',1;
DELETE target FROM events target JOIN deleted d ON CONVERT(varbinary(max),target.[sequence])=CONVERT(varbinary(max),d.[sequence]);
END
/
