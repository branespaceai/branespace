CREATE TRIGGER native_stat_values_before_update ON native_stat_values INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- native_stat_value_immutable
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50032,'Rebuild native statistics from their source events',1;
UPDATE target SET [value]=i.[value] FROM native_stat_values target JOIN inserted i ON CONVERT(varbinary(max),target.[source_event_id])=CONVERT(varbinary(max),i.[source_event_id]) AND CONVERT(varbinary(max),target.[metric_id])=CONVERT(varbinary(max),i.[metric_id]);
END
/
