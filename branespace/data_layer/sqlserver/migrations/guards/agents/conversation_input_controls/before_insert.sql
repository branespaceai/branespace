CREATE TRIGGER conversation_input_controls_before_insert ON conversation_input_controls INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- input_control_history_guard_ins
 SET NOCOUNT ON;
DECLARE @g5ed006f9_new_history_id nvarchar(36);
 DECLARE @g5ed006f9_new_latest_event_id nvarchar(36);
 DECLARE @g5ed006f9_new_session_id nvarchar(36);
 DECLARE @g5ed006f9_matching_facts BIGINT;
 DECLARE g5ed006f9_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[history_id],i.[latest_event_id],i.[session_id] FROM inserted i;
 OPEN g5ed006f9_rows;
 FETCH NEXT FROM g5ed006f9_rows INTO @g5ed006f9_new_history_id,@g5ed006f9_new_latest_event_id,@g5ed006f9_new_session_id;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=0 AND @g5ed006f9_new_history_id<>@g5ed006f9_new_history_id BEGIN
        THROW 50013,'Queue control history is immutable',1;
    END;
    SELECT @g5ed006f9_matching_facts=COUNT(*) FROM events e WHERE e.id=@g5ed006f9_new_latest_event_id
        AND e.event_type='kernel.conversation_inputs.control.updated'
        AND e.source='kernel.conversation_inputs'
        AND ((CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'session_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'session_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (([__core__].core_json_scalar(e.payload_json,N'$',N'session_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g5ed006f9_new_session_id AND (([__core__].core_json_scalar(e.payload_json,N'$',N'history_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8 = @g5ed006f9_new_history_id);
    IF @g5ed006f9_matching_facts<>1 BEGIN
        THROW 50014,'Queue control history requires its canonical event',1;
    END;
 g5ed006f9_continue:
 FETCH NEXT FROM g5ed006f9_rows INTO @g5ed006f9_new_history_id,@g5ed006f9_new_latest_event_id,@g5ed006f9_new_session_id;
 END;
 CLOSE g5ed006f9_rows;
 DEALLOCATE g5ed006f9_rows;
INSERT INTO conversation_input_controls ([session_id],[history_id],[revision],[paused],[reviewed_turn_id],[latest_event_id]) SELECT [session_id],[history_id],[revision],[paused],[reviewed_turn_id],[latest_event_id] FROM inserted;
END
/
