CREATE TRIGGER managed_migration_steps_before_update ON managed_migration_steps INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- managed_steps_immutable_upd
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50033,'Managed migration history is append only',1;
UPDATE target SET [step_id]=i.[step_id],[checksum]=i.[checksum],[outcome]=i.[outcome] FROM managed_migration_steps target JOIN inserted i ON CONVERT(varbinary(max),target.[revision])=CONVERT(varbinary(max),i.[revision]);
END
/
