CREATE TRIGGER managed_namespace_history_before_update ON managed_namespace_history INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- managed_history_immutable_upd
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50033,'Managed namespace history is append only',1;
UPDATE target SET [store_id]=i.[store_id],[history_id]=i.[history_id],[generation]=i.[generation],[phase]=i.[phase],[schema_checksum]=i.[schema_checksum] FROM managed_namespace_history target JOIN inserted i ON CONVERT(varbinary(max),target.[revision])=CONVERT(varbinary(max),i.[revision]);
END
/
