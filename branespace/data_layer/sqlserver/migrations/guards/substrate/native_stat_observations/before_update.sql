CREATE TRIGGER native_stat_observations_before_update ON native_stat_observations INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- native_stat_observation_immutable
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50032,'Rebuild native statistics from their source events',1;
UPDATE target SET [invocation_id]=i.[invocation_id] FROM native_stat_observations target JOIN inserted i ON CONVERT(varbinary(max),target.[source_event_id])=CONVERT(varbinary(max),i.[source_event_id]);
END
/
