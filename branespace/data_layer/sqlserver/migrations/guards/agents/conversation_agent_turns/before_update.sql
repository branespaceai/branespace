CREATE TRIGGER conversation_agent_turns_before_update ON conversation_agent_turns INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- turn_history_cohort_guard_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[turn_id])=CONVERT(varbinary(max),d.[turn_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g16855334_new_accepted_event_id nvarchar(36);
 DECLARE @g16855334_new_accepted_event_sequence BIGINT;
 DECLARE @g16855334_new_conversation_id nvarchar(36);
 DECLARE @g16855334_new_history_id nvarchar(36);
 DECLARE @g16855334_new_turn_id nvarchar(36);
 DECLARE @g16855334_old_history_id nvarchar(36);
 DECLARE @g16855334_matches BIGINT;
 DECLARE g16855334_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[accepted_event_id],i.[accepted_event_sequence],i.[conversation_id],i.[history_id],i.[turn_id],d.[history_id] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[turn_id])=CONVERT(varbinary(max),d.[turn_id]);
 OPEN g16855334_rows;
 FETCH NEXT FROM g16855334_rows INTO @g16855334_new_accepted_event_id,@g16855334_new_accepted_event_sequence,@g16855334_new_conversation_id,@g16855334_new_history_id,@g16855334_new_turn_id,@g16855334_old_history_id;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND @g16855334_new_history_id <> @g16855334_old_history_id BEGIN
        THROW 50011,'Turn history is immutable',1;
    END;
    SELECT @g16855334_matches=COUNT(*) FROM events e
    WHERE e.id=@g16855334_new_accepted_event_id AND e.sequence=@g16855334_new_accepted_event_sequence
        AND e.event_type='kernel.conversation.turn.accepted' AND e.source='kernel.conversation.runtime'
        AND ((CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string' AND (CASE ((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='string')
        AND (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'turn_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'turn_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)=@g16855334_new_turn_id
        AND (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'conversation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'conversation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)=@g16855334_new_conversation_id
        AND CASE WHEN ((CASE WHEN EXISTS(SELECT 1 FROM OPENJSON(e.payload_json,N'$') WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'managed')) THEN 1 ELSE 0 END)=1)
            THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.managed',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$.managed',N'history_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.managed',N'history_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$.managed',N'history_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)
            ELSE (SELECT history_id FROM core_storage_identity WHERE singleton=1) END = @g16855334_new_history_id;
    IF @g16855334_matches <> 1 BEGIN
        THROW 50012,'Turn history requires canonical acceptance',1;
    END;
 g16855334_continue:
 FETCH NEXT FROM g16855334_rows INTO @g16855334_new_accepted_event_id,@g16855334_new_accepted_event_sequence,@g16855334_new_conversation_id,@g16855334_new_history_id,@g16855334_new_turn_id,@g16855334_old_history_id;
 END;
 CLOSE g16855334_rows;
 DEALLOCATE g16855334_rows;
UPDATE target SET [conversation_id]=i.[conversation_id],[submitted_message_id]=i.[submitted_message_id],[submitted_content_object_id]=i.[submitted_content_object_id],[preset_id]=i.[preset_id],[preset_revision]=i.[preset_revision],[preset_display_name]=i.[preset_display_name],[agent_provider_id]=i.[agent_provider_id],[agent_provider_plugin_id]=i.[agent_provider_plugin_id],[conversation_authority_agent_provider_id]=i.[conversation_authority_agent_provider_id],[conversation_authority_agent_provider_plugin_id]=i.[conversation_authority_agent_provider_plugin_id],[web_presenter_session_id]=i.[web_presenter_session_id],[model_provider_id]=i.[model_provider_id],[model_provider_plugin_id]=i.[model_provider_plugin_id],[model_id]=i.[model_id],[execution_profile]=i.[execution_profile],[state]=i.[state],[revision]=i.[revision],[command_origin]=i.[command_origin],[claimed_generation_id]=i.[claimed_generation_id],[agent_run_invocation_id]=i.[agent_run_invocation_id],[job_id]=i.[job_id],[run_id]=i.[run_id],[move_id]=i.[move_id],[output_message_id]=i.[output_message_id],[output_content_object_id]=i.[output_content_object_id],[accepted_event_id]=i.[accepted_event_id],[accepted_event_sequence]=i.[accepted_event_sequence],[latest_event_id]=i.[latest_event_id],[latest_event_sequence]=i.[latest_event_sequence],[reason_code]=i.[reason_code],[reason]=i.[reason],[created_at]=i.[created_at],[updated_at]=i.[updated_at],[started_at]=i.[started_at],[terminal_at]=i.[terminal_at],[history_id]=i.[history_id] FROM conversation_agent_turns target JOIN inserted i ON CONVERT(varbinary(max),target.[turn_id])=CONVERT(varbinary(max),i.[turn_id]);
END
/
