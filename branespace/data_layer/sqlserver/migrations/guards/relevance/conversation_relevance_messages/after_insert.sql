CREATE TRIGGER conversation_relevance_messages_after_insert ON conversation_relevance_messages AFTER INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- conversation_relevance_change_ins
 SET NOCOUNT ON;
DECLARE @g91f0c9da_new_changed_event_sequence BIGINT;
 DECLARE @g91f0c9da_new_message_id nvarchar(36);
 DECLARE g91f0c9da_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[changed_event_sequence],i.[message_id] FROM inserted i;
 OPEN g91f0c9da_rows;
 FETCH NEXT FROM g91f0c9da_rows INTO @g91f0c9da_new_changed_event_sequence,@g91f0c9da_new_message_id;
 WHILE @@FETCH_STATUS=0 BEGIN
IF 1=1 OR @g91f0c9da_new_changed_event_sequence<>@g91f0c9da_new_changed_event_sequence BEGIN
        UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
        IF @@ROWCOUNT<>1 BEGIN THROW 50024,'Message source writer is unavailable',1; END;
        INSERT INTO conversation_relevance_changes(corpus_revision,message_id,source_event_sequence)
        SELECT COALESCE(MAX(corpus_revision),0)+1,@g91f0c9da_new_message_id,@g91f0c9da_new_changed_event_sequence
        FROM conversation_relevance_changes;
    END;
 g91f0c9da_continue:
 FETCH NEXT FROM g91f0c9da_rows INTO @g91f0c9da_new_changed_event_sequence,@g91f0c9da_new_message_id;
 END;
 CLOSE g91f0c9da_rows;
 DEALLOCATE g91f0c9da_rows;

END
/
