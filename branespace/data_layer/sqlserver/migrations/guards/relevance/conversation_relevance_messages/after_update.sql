CREATE TRIGGER conversation_relevance_messages_after_update ON conversation_relevance_messages AFTER UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- conversation_relevance_change_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[message_id])=CONVERT(varbinary(max),d.[message_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @ged15cc00_new_changed_event_sequence BIGINT;
 DECLARE @ged15cc00_new_eligible TINYINT;
 DECLARE @ged15cc00_new_message_id nvarchar(36);
 DECLARE @ged15cc00_old_changed_event_sequence BIGINT;
 DECLARE @ged15cc00_old_eligible TINYINT;
 DECLARE ged15cc00_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[changed_event_sequence],i.[eligible],i.[message_id],d.[changed_event_sequence],d.[eligible] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[message_id])=CONVERT(varbinary(max),d.[message_id]);
 OPEN ged15cc00_rows;
 FETCH NEXT FROM ged15cc00_rows INTO @ged15cc00_new_changed_event_sequence,@ged15cc00_new_eligible,@ged15cc00_new_message_id,@ged15cc00_old_changed_event_sequence,@ged15cc00_old_eligible;
 WHILE @@FETCH_STATUS=0 BEGIN
IF NOT ((CONVERT(varbinary(max),@ged15cc00_new_eligible)=CONVERT(varbinary(max),@ged15cc00_old_eligible) OR (@ged15cc00_new_eligible IS NULL AND @ged15cc00_old_eligible IS NULL))) OR NOT ((CONVERT(varbinary(max),@ged15cc00_new_changed_event_sequence)=CONVERT(varbinary(max),@ged15cc00_old_changed_event_sequence) OR (@ged15cc00_new_changed_event_sequence IS NULL AND @ged15cc00_old_changed_event_sequence IS NULL))) BEGIN
IF 1=0 OR @ged15cc00_new_changed_event_sequence<>@ged15cc00_old_changed_event_sequence BEGIN
        UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
        IF @@ROWCOUNT<>1 BEGIN THROW 50024,'Message source writer is unavailable',1; END;
        INSERT INTO conversation_relevance_changes(corpus_revision,message_id,source_event_sequence)
        SELECT COALESCE(MAX(corpus_revision),0)+1,@ged15cc00_new_message_id,@ged15cc00_new_changed_event_sequence
        FROM conversation_relevance_changes;
    END;
END;
 ged15cc00_continue:
 FETCH NEXT FROM ged15cc00_rows INTO @ged15cc00_new_changed_event_sequence,@ged15cc00_new_eligible,@ged15cc00_new_message_id,@ged15cc00_old_changed_event_sequence,@ged15cc00_old_eligible;
 END;
 CLOSE ged15cc00_rows;
 DEALLOCATE ged15cc00_rows;

END
/
