CREATE TRIGGER conversation_agent_turns_before_insert ON conversation_agent_turns INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- turn_history_cohort_guard_ins
 SET NOCOUNT ON;
DECLARE @g804a6eb8_new_accepted_event_id nvarchar(36);
 DECLARE @g804a6eb8_new_accepted_event_sequence BIGINT;
 DECLARE @g804a6eb8_new_conversation_id nvarchar(36);
 DECLARE @g804a6eb8_new_history_id nvarchar(36);
 DECLARE @g804a6eb8_new_turn_id nvarchar(36);
 DECLARE @g804a6eb8_matches BIGINT;
 DECLARE g804a6eb8_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[accepted_event_id],i.[accepted_event_sequence],i.[conversation_id],i.[history_id],i.[turn_id] FROM inserted i;
 OPEN g804a6eb8_rows;
 FETCH NEXT FROM g804a6eb8_rows INTO @g804a6eb8_new_accepted_event_id,@g804a6eb8_new_accepted_event_sequence,@g804a6eb8_new_conversation_id,@g804a6eb8_new_history_id,@g804a6eb8_new_turn_id;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=0 AND @g804a6eb8_new_history_id <> @g804a6eb8_new_history_id BEGIN
        THROW 50011,'Turn history is immutable',1;
    END;
    SELECT @g804a6eb8_matches=COUNT(*) FROM events e
    WHERE e.id=@g804a6eb8_new_accepted_event_id AND e.sequence=@g804a6eb8_new_accepted_event_sequence
        AND e.event_type='kernel.conversation.turn.accepted' AND e.source='kernel.conversation.runtime'
        AND ((CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string')
        AND (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'turn_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'turn_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)=@g804a6eb8_new_turn_id
        AND (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'conversation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'conversation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)=@g804a6eb8_new_conversation_id
        AND CASE WHEN ((CASE WHEN EXISTS(SELECT 1 FROM OPENJSON(e.payload_json,N'$') WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'managed')) THEN 1 ELSE 0 END)=1)
            THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.managed',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$.managed',N'history_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.managed',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$.managed',N'history_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)
            ELSE (SELECT history_id FROM core_storage_identity WHERE singleton=1) END = @g804a6eb8_new_history_id;
    IF @g804a6eb8_matches <> 1 BEGIN
        THROW 50012,'Turn history requires canonical acceptance',1;
    END;
 g804a6eb8_continue:
 FETCH NEXT FROM g804a6eb8_rows INTO @g804a6eb8_new_accepted_event_id,@g804a6eb8_new_accepted_event_sequence,@g804a6eb8_new_conversation_id,@g804a6eb8_new_history_id,@g804a6eb8_new_turn_id;
 END;
 CLOSE g804a6eb8_rows;
 DEALLOCATE g804a6eb8_rows;
INSERT INTO conversation_agent_turns ([turn_id],[conversation_id],[submitted_message_id],[submitted_content_object_id],[preset_id],[preset_revision],[preset_display_name],[agent_provider_id],[agent_provider_plugin_id],[conversation_authority_agent_provider_id],[conversation_authority_agent_provider_plugin_id],[web_presenter_session_id],[model_provider_id],[model_provider_plugin_id],[model_id],[execution_profile],[state],[revision],[command_origin],[claimed_generation_id],[agent_run_invocation_id],[job_id],[run_id],[move_id],[output_message_id],[output_content_object_id],[accepted_event_id],[accepted_event_sequence],[latest_event_id],[latest_event_sequence],[reason_code],[reason],[created_at],[updated_at],[started_at],[terminal_at],[history_id]) SELECT [turn_id],[conversation_id],[submitted_message_id],[submitted_content_object_id],[preset_id],[preset_revision],[preset_display_name],[agent_provider_id],[agent_provider_plugin_id],[conversation_authority_agent_provider_id],[conversation_authority_agent_provider_plugin_id],[web_presenter_session_id],[model_provider_id],[model_provider_plugin_id],[model_id],[execution_profile],[state],[revision],[command_origin],[claimed_generation_id],[agent_run_invocation_id],[job_id],[run_id],[move_id],[output_message_id],[output_content_object_id],[accepted_event_id],[accepted_event_sequence],[latest_event_id],[latest_event_sequence],[reason_code],[reason],[created_at],[updated_at],[started_at],[terminal_at],[history_id] FROM inserted;
END
/
