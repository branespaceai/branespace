CREATE TRIGGER conversation_input_controls_before_update ON conversation_input_controls INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- input_control_history_guard_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[history_id])=CONVERT(varbinary(max),d.[history_id]) AND CONVERT(varbinary(max),i.[session_id])=CONVERT(varbinary(max),d.[session_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g2f7d4b37_new_history_id nvarchar(36);
 DECLARE @g2f7d4b37_new_latest_event_id nvarchar(36);
 DECLARE @g2f7d4b37_new_session_id nvarchar(36);
 DECLARE @g2f7d4b37_old_history_id nvarchar(36);
 DECLARE @g2f7d4b37_matching_facts BIGINT;
 DECLARE g2f7d4b37_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[history_id],i.[latest_event_id],i.[session_id],d.[history_id] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[history_id])=CONVERT(varbinary(max),d.[history_id]) AND CONVERT(varbinary(max),i.[session_id])=CONVERT(varbinary(max),d.[session_id]);
 OPEN g2f7d4b37_rows;
 FETCH NEXT FROM g2f7d4b37_rows INTO @g2f7d4b37_new_history_id,@g2f7d4b37_new_latest_event_id,@g2f7d4b37_new_session_id,@g2f7d4b37_old_history_id;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND @g2f7d4b37_new_history_id<>@g2f7d4b37_old_history_id BEGIN
        THROW 50013,'Queue control history is immutable',1;
    END;
    SELECT @g2f7d4b37_matching_facts=COUNT(*) FROM events e WHERE e.id=@g2f7d4b37_new_latest_event_id
        AND e.event_type='kernel.conversation_inputs.control.updated'
        AND e.source='kernel.conversation_inputs'
        AND ((CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'session_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'session_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(e.payload_json,N'$',N'session_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g2f7d4b37_new_session_id AND (([__core__].core_json_scalar(e.payload_json,N'$',N'history_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g2f7d4b37_new_history_id);
    IF @g2f7d4b37_matching_facts<>1 BEGIN
        THROW 50014,'Queue control history requires its canonical event',1;
    END;
 g2f7d4b37_continue:
 FETCH NEXT FROM g2f7d4b37_rows INTO @g2f7d4b37_new_history_id,@g2f7d4b37_new_latest_event_id,@g2f7d4b37_new_session_id,@g2f7d4b37_old_history_id;
 END;
 CLOSE g2f7d4b37_rows;
 DEALLOCATE g2f7d4b37_rows;
UPDATE target SET [revision]=i.[revision],[paused]=i.[paused],[reviewed_turn_id]=i.[reviewed_turn_id],[latest_event_id]=i.[latest_event_id] FROM conversation_input_controls target JOIN inserted i ON CONVERT(varbinary(max),target.[history_id])=CONVERT(varbinary(max),i.[history_id]) AND CONVERT(varbinary(max),target.[session_id])=CONVERT(varbinary(max),i.[session_id]);
END
/
