CREATE TRIGGER events_before_update ON events INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- events_append_only_upd
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50002,'Events are append-only',1;
UPDATE target SET [id]=i.[id],[event_type]=i.[event_type],[actor_id]=i.[actor_id],[source]=i.[source],[payload_json]=i.[payload_json],[created_at]=i.[created_at] FROM events target JOIN inserted i ON CONVERT(varbinary(max),target.[sequence])=CONVERT(varbinary(max),i.[sequence]);
END
/
