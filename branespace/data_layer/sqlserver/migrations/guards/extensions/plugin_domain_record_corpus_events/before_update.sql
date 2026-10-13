CREATE TRIGGER plugin_domain_record_corpus_events_before_update ON plugin_domain_record_corpus_events INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- domain_record_corpus_events_guard_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[corpus_revision])=CONVERT(varbinary(max),d.[corpus_revision])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g47a9c066_new_source_event_sequence BIGINT;
 DECLARE @g47a9c066_valid BIGINT;
 DECLARE g47a9c066_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[source_event_sequence] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[corpus_revision])=CONVERT(varbinary(max),d.[corpus_revision]);
 OPEN g47a9c066_rows;
 FETCH NEXT FROM g47a9c066_rows INTO @g47a9c066_new_source_event_sequence;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF NOT 1=0 BEGIN THROW 50026,'Domain record corpus mappings are immutable',1; END;
    SELECT @g47a9c066_valid=COUNT(*) FROM events WHERE sequence=@g47a9c066_new_source_event_sequence AND source='kernel.domain_records';
    IF @g47a9c066_valid<>1 BEGIN THROW 50026,'Domain record corpus mapping requires its canonical event',1; END;
 g47a9c066_continue:
 FETCH NEXT FROM g47a9c066_rows INTO @g47a9c066_new_source_event_sequence;
 END;
 CLOSE g47a9c066_rows;
 DEALLOCATE g47a9c066_rows;
UPDATE target SET [source_event_sequence]=i.[source_event_sequence] FROM plugin_domain_record_corpus_events target JOIN inserted i ON CONVERT(varbinary(max),target.[corpus_revision])=CONVERT(varbinary(max),i.[corpus_revision]);
END
/
