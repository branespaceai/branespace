CREATE TRIGGER events_after_insert ON events AFTER INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- conversation_relevance_event
 SET NOCOUNT ON;
DECLARE @gd2864183_new_event_type nvarchar(512);
 DECLARE @gd2864183_new_payload_json nvarchar(max);
 DECLARE @gd2864183_new_sequence BIGINT;
 DECLARE @gd2864183_new_source nvarchar(512);
 DECLARE @gd2864183_conversation_id_value nvarchar(36);
 DECLARE @gd2864183_turn_id_value nvarchar(36);
 DECLARE @gd2864183_message_id_value nvarchar(36);
 DECLARE @gd2864183_object_id_value nvarchar(64);
 DECLARE @gd2864183_role_value nvarchar(9);
 DECLARE @gd2864183_eligible_value TINYINT;
 DECLARE gd2864183_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[event_type],i.[payload_json],i.[sequence],i.[source] FROM inserted i;
 OPEN gd2864183_rows;
 FETCH NEXT FROM gd2864183_rows INTO @gd2864183_new_event_type,@gd2864183_new_payload_json,@gd2864183_new_sequence,@gd2864183_new_source;
 WHILE @@FETCH_STATUS=0 BEGIN

    
    
    
    
    
    IF @gd2864183_new_source='kernel.conversation.runtime' BEGIN
        IF @gd2864183_new_event_type IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.completed') BEGIN
            SET @gd2864183_conversation_id_value=CASE WHEN ((CASE [__core__].core_json_type(@gd2864183_new_payload_json,N'$',N'conversation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' AND (LEN(((([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'conversation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN (([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'conversation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END;
            SET @gd2864183_turn_id_value=CASE WHEN ((CASE [__core__].core_json_type(@gd2864183_new_payload_json,N'$',N'turn_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' AND (LEN(((([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'turn_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN (([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'turn_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END;
            IF @gd2864183_new_event_type='kernel.conversation.turn.accepted' BEGIN
                SET @gd2864183_role_value='user';
                SET @gd2864183_message_id_value=CASE WHEN ((CASE [__core__].core_json_type(@gd2864183_new_payload_json,N'$',N'submitted_message_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' AND (LEN(((([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'submitted_message_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN (([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'submitted_message_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END;
                SET @gd2864183_object_id_value=CASE WHEN ((CASE [__core__].core_json_type(@gd2864183_new_payload_json,N'$',N'submitted_content_object_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' AND (LEN(((([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'submitted_content_object_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=64 THEN (([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'submitted_content_object_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END;
            END ELSE BEGIN
                SET @gd2864183_role_value='assistant';
                SET @gd2864183_message_id_value=CASE WHEN ((CASE [__core__].core_json_type(@gd2864183_new_payload_json,N'$',N'output_message_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' AND (LEN(((([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'output_message_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN (([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'output_message_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END;
                SET @gd2864183_object_id_value=CASE WHEN ((CASE [__core__].core_json_type(@gd2864183_new_payload_json,N'$',N'output_content_object_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' AND (LEN(((([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'output_content_object_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=64 THEN (([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'output_content_object_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END;
            END;
            SELECT @gd2864183_eligible_value=COALESCE(MAX(1-archived),1) FROM conversation_agent_sessions WHERE conversation_id=@gd2864183_conversation_id_value;
            INSERT INTO conversation_relevance_messages VALUES(@gd2864183_message_id_value,@gd2864183_conversation_id_value,@gd2864183_turn_id_value,@gd2864183_object_id_value,@gd2864183_role_value,@gd2864183_eligible_value,@gd2864183_new_sequence,@gd2864183_new_sequence);
        END ELSE IF @gd2864183_new_event_type IN ('kernel.conversation.session.archived','kernel.conversation.session.restored','kernel.conversation.session.deleted') BEGIN
            SET @gd2864183_conversation_id_value=CASE WHEN ((CASE [__core__].core_json_type(@gd2864183_new_payload_json,N'$',N'session_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' AND (LEN(((([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'session_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN (([__core__].core_json_scalar(@gd2864183_new_payload_json,N'$',N'session_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END;
            SET @gd2864183_eligible_value=CASE WHEN @gd2864183_new_event_type='kernel.conversation.session.restored' THEN 1 ELSE 0 END;
            UPDATE conversation_relevance_messages SET eligible=@gd2864183_eligible_value,changed_event_sequence=@gd2864183_new_sequence WHERE conversation_id=@gd2864183_conversation_id_value;
        END;
    END;
 gd2864183_continue:
 FETCH NEXT FROM gd2864183_rows INTO @gd2864183_new_event_type,@gd2864183_new_payload_json,@gd2864183_new_sequence,@gd2864183_new_source;
 END;
 CLOSE gd2864183_rows;
 DEALLOCATE gd2864183_rows;

END
/
