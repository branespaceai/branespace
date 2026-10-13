CREATE TRIGGER plugin_domain_record_corpus_events_before_delete ON plugin_domain_record_corpus_events INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- domain_record_corpus_events_guard_del
 SET NOCOUNT ON;
DECLARE @gc748db77_old_source_event_sequence BIGINT;
 DECLARE @gc748db77_valid BIGINT;
 DECLARE gc748db77_rows CURSOR LOCAL FAST_FORWARD FOR SELECT d.[source_event_sequence] FROM deleted d;
 OPEN gc748db77_rows;
 FETCH NEXT FROM gc748db77_rows INTO @gc748db77_old_source_event_sequence;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF NOT 1=0 BEGIN THROW 50026,'Domain record corpus mappings are immutable',1; END;
    SELECT @gc748db77_valid=COUNT(*) FROM events WHERE sequence=@gc748db77_old_source_event_sequence AND source='kernel.domain_records';
    IF @gc748db77_valid<>1 BEGIN THROW 50026,'Domain record corpus mapping requires its canonical event',1; END;
 gc748db77_continue:
 FETCH NEXT FROM gc748db77_rows INTO @gc748db77_old_source_event_sequence;
 END;
 CLOSE gc748db77_rows;
 DEALLOCATE gc748db77_rows;
DELETE target FROM plugin_domain_record_corpus_events target JOIN deleted d ON CONVERT(varbinary(max),target.[corpus_revision])=CONVERT(varbinary(max),d.[corpus_revision]);
END
/
