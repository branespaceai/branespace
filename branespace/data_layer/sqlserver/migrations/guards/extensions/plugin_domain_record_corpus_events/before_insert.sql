CREATE TRIGGER plugin_domain_record_corpus_events_before_insert ON plugin_domain_record_corpus_events INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- domain_record_corpus_events_guard_ins
 SET NOCOUNT ON;
DECLARE @gaf383679_new_source_event_sequence BIGINT;
 DECLARE @gaf383679_valid BIGINT;
 DECLARE gaf383679_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[source_event_sequence] FROM inserted i;
 OPEN gaf383679_rows;
 FETCH NEXT FROM gaf383679_rows INTO @gaf383679_new_source_event_sequence;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF NOT 1=1 BEGIN THROW 50026,'Domain record corpus mappings are immutable',1; END;
    SELECT @gaf383679_valid=COUNT(*) FROM events WHERE sequence=@gaf383679_new_source_event_sequence AND source='kernel.domain_records';
    IF @gaf383679_valid<>1 BEGIN THROW 50026,'Domain record corpus mapping requires its canonical event',1; END;
 gaf383679_continue:
 FETCH NEXT FROM gaf383679_rows INTO @gaf383679_new_source_event_sequence;
 END;
 CLOSE gaf383679_rows;
 DEALLOCATE gaf383679_rows;
INSERT INTO plugin_domain_record_corpus_events ([corpus_revision],[source_event_sequence]) SELECT [corpus_revision],[source_event_sequence] FROM inserted;
END
/
