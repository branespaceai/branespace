-- Runtime may catch a native statement failure; an AFTER guard must never leave
-- its already-applied source write committable. Preserve the original bodies
-- and all prior receipt bytes while making these failures transaction-fatal.
-- INSTEAD OF validation guards are deliberately unchanged.
/
CREATE OR ALTER TRIGGER structured_content_prune ON structured_content_references AFTER DELETE
AS BEGIN
    SET XACT_ABORT ON; SET NOCOUNT ON;
    DELETE o FROM structured_content_objects o JOIN deleted d ON d.object_id=o.object_id
        WHERE NOT EXISTS (SELECT 1 FROM structured_content_references r WHERE r.object_id=o.object_id);
END
/
CREATE OR ALTER TRIGGER relevance_vector_immutable_0 ON relevance_vector_spaces AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE OR ALTER TRIGGER relevance_vector_immutable_1 ON relevance_vector_generations AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE OR ALTER TRIGGER relevance_vector_immutable_2 ON relevance_vector_message_versions AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE OR ALTER TRIGGER relevance_vector_immutable_3 ON relevance_message_vectors AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE OR ALTER TRIGGER relevance_vector_dimensions ON relevance_message_vectors AFTER INSERT
AS BEGIN SET XACT_ABORT ON;
    IF EXISTS (SELECT 1 FROM inserted i WHERE NOT EXISTS (SELECT 1 FROM relevance_vector_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=i.job_id AND DATALENGTH(i.vector_data)=s.dimensions*4))
        THROW 50024,'Vector dimensions differ',1;
END
/
CREATE OR ALTER TRIGGER relevance_lexical_immutable ON relevance_message_lexical_terms AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE OR ALTER TRIGGER relevance_journal_update_guard ON relevance_projection_operation_journal AFTER UPDATE AS BEGIN SET XACT_ABORT ON; IF EXISTS (SELECT 1 FROM inserted n FULL JOIN deleted o ON n.operation_id=o.operation_id WHERE n.operation_id IS NULL OR o.operation_id IS NULL OR (o.operation_id<>n.operation_id OR o.job_id<>n.job_id OR o.operation_digest<>n.operation_digest OR o.operation_kind<>n.operation_kind OR o.opening_acquisition_generation<>n.opening_acquisition_generation OR o.opening_checkpoint_revision<>n.opening_checkpoint_revision OR o.opening_target_revision<>n.opening_target_revision OR o.target_corpus_revision<>n.target_corpus_revision OR o.from_revision<>n.from_revision OR o.through_revision<>n.through_revision OR COALESCE(o.batch_digest,'-')<>COALESCE(n.batch_digest,'-') OR o.opened_at<>n.opened_at OR COALESCE(o.execute_request_digest,'-')<>COALESCE(n.execute_request_digest,'-') OR n.revision<>o.revision+1 OR NOT ((o.state='reserved' AND n.state IN ('embedding_dispatched','completed','aborted','effect_unresolved')) OR (o.state='embedding_dispatched' AND n.state IN ('completed','effect_unresolved'))) OR (n.state<>'embedding_dispatched' AND n.embedding_was_dispatched<>o.embedding_was_dispatched))) THROW 50025,'Projection journal transition conflicts',1; END
/
CREATE OR ALTER TRIGGER relevance_journal_delete_guard ON relevance_projection_operation_journal AFTER DELETE AS BEGIN SET XACT_ABORT ON; THROW 50025,'Projection journal history is retained',1; END
/
CREATE OR ALTER TRIGGER relevance_retirement_guard ON relevance_projection_retirements AFTER UPDATE, DELETE AS
BEGIN SET XACT_ABORT ON; THROW 50026,'Projection retirement history is immutable',1; END
/
CREATE OR ALTER TRIGGER relevance_generation_update_guard ON relevance_projection_generations AFTER UPDATE AS
BEGIN
    SET XACT_ABORT ON;
    IF EXISTS (SELECT 1 FROM inserted n FULL JOIN deleted o ON n.job_id=o.job_id
        WHERE n.job_id IS NULL OR o.job_id IS NULL OR (o.job_id<>n.job_id
    OR COALESCE(o.base_job_id,'-')<>COALESCE(n.base_job_id,'-')
    OR o.created_operation_id<>n.created_operation_id
    OR (o.state<>'building' AND NOT (o.state='ready' AND n.state='abandoned'
        AND EXISTS (SELECT 1 FROM relevance_projection_retirements r WHERE r.job_id=o.job_id)))
    OR n.revision<>o.revision+1
    OR n.indexed_through_revision<o.indexed_through_revision
    OR n.inherited_state_materialized<o.inherited_state_materialized))
        THROW 50026,'Projection generation transition conflicts',1;
END
/
CREATE OR ALTER TRIGGER relevance_generation_delete_guard ON relevance_projection_generations AFTER DELETE AS
BEGIN SET XACT_ABORT ON; THROW 50026,'Projection generation history is retained',1; END
/
CREATE OR ALTER TRIGGER relevance_record_immutable_0 ON relevance_vector_facets AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Record vector facts are immutable',1; END
/
CREATE OR ALTER TRIGGER relevance_record_immutable_1 ON relevance_vector_generation_facets AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Record vector facts are immutable',1; END
/
CREATE OR ALTER TRIGGER relevance_record_immutable_2 ON relevance_vector_record_versions AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Record vector facts are immutable',1; END
/
CREATE OR ALTER TRIGGER relevance_record_immutable_3 ON relevance_record_vectors AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Record vector facts are immutable',1; END
/
CREATE OR ALTER TRIGGER relevance_record_immutable_4 ON relevance_record_lexical_terms AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Record vector facts are immutable',1; END
/
CREATE OR ALTER TRIGGER relevance_record_dimensions ON relevance_record_vectors AFTER INSERT AS BEGIN SET XACT_ABORT ON; IF EXISTS (SELECT 1 FROM inserted i LEFT JOIN relevance_vector_generations g ON g.job_id=i.job_id LEFT JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE s.space_digest IS NULL OR DATALENGTH(i.vector_data)<>s.dimensions*4) THROW 50024,'Vector dimensions differ',1; END
/
CREATE OR ALTER TRIGGER memory_corpus_dimensions ON memory_corpus_vectors AFTER INSERT AS BEGIN SET XACT_ABORT ON; IF EXISTS(SELECT 1 FROM inserted i LEFT JOIN memory_corpus_generations g ON g.scope_key=i.scope_key AND g.generation_pin=i.generation_pin LEFT JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE s.space_digest IS NULL OR DATALENGTH(i.vector_data)<>s.dimensions*4) THROW 50024,'Memory vector dimensions differ',1; END
/
CREATE OR ALTER TRIGGER memory_corpus_immutable_0 ON memory_corpus_generations AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Memory facts are immutable',1; END
/
CREATE OR ALTER TRIGGER memory_corpus_immutable_1 ON memory_corpus_retentions AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Memory facts are immutable',1; END
/
CREATE OR ALTER TRIGGER memory_corpus_immutable_2 ON memory_corpus_revisions AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Memory facts are immutable',1; END
/
CREATE OR ALTER TRIGGER memory_corpus_immutable_3 ON memory_corpus_vectors AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Memory facts are immutable',1; END
/
CREATE OR ALTER TRIGGER memory_corpus_immutable_4_update ON memory_corpus_forget_actions AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Memory facts are immutable',1; END
/
CREATE OR ALTER TRIGGER memory_corpus_immutable_4_delete ON memory_corpus_forget_actions AFTER DELETE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Memory facts are immutable',1; END
/
CREATE OR ALTER TRIGGER memory_corpus_immutable_5_update ON memory_corpus_tombstones AFTER UPDATE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Memory facts are immutable',1; END
/
CREATE OR ALTER TRIGGER memory_corpus_immutable_5_delete ON memory_corpus_tombstones AFTER DELETE AS BEGIN SET XACT_ABORT ON; THROW 50024,'Memory facts are immutable',1; END
/
CREATE OR ALTER TRIGGER agent_run_sequential_delegations_after_insert ON agent_run_sequential_delegations AFTER INSERT AS
BEGIN
 SET XACT_ABORT ON;
 SET NOCOUNT ON;
-- sequential_prefix_initialize
 SET NOCOUNT ON;
DECLARE @gc4ed52ed_new_delegation_id nvarchar(36);
 DECLARE @gc4ed52ed_new_run_id nvarchar(36);
 DECLARE gc4ed52ed_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[delegation_id],i.[run_id] FROM inserted i;
 OPEN gc4ed52ed_rows;
 FETCH NEXT FROM gc4ed52ed_rows INTO @gc4ed52ed_new_delegation_id,@gc4ed52ed_new_run_id;
 WHILE @@FETCH_STATUS=0 BEGIN
INSERT INTO agent_run_sequential_move_prefixes(delegation_id,run_id) VALUES (@gc4ed52ed_new_delegation_id,@gc4ed52ed_new_run_id);
 gc4ed52ed_continue:
 FETCH NEXT FROM gc4ed52ed_rows INTO @gc4ed52ed_new_delegation_id,@gc4ed52ed_new_run_id;
 END;
 CLOSE gc4ed52ed_rows;
 DEALLOCATE gc4ed52ed_rows;

END
/
CREATE OR ALTER TRIGGER moves_after_insert ON moves AFTER INSERT AS
BEGIN
 SET XACT_ABORT ON;
 SET NOCOUNT ON;
-- sequential_move_prefix_update_ins
 SET NOCOUNT ON;
DECLARE @g55e31309_new_id nvarchar(36);
 DECLARE @g55e31309_new_run_id nvarchar(36);
 DECLARE @g55e31309_new_state nvarchar(9);
 DECLARE g55e31309_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[id],i.[run_id],i.[state] FROM inserted i;
 OPEN g55e31309_rows;
 FETCH NEXT FROM g55e31309_rows INTO @g55e31309_new_id,@g55e31309_new_run_id,@g55e31309_new_state;
 WHILE @@FETCH_STATUS=0 BEGIN
IF 1=1 BEGIN
        UPDATE agent_run_sequential_move_prefixes SET move_count=move_count+1,last_move_id=@g55e31309_new_id,last_move_state=@g55e31309_new_state
            WHERE run_id=@g55e31309_new_run_id;
    END ELSE BEGIN
        UPDATE agent_run_sequential_move_prefixes SET last_move_state=@g55e31309_new_state
            WHERE run_id=@g55e31309_new_run_id AND last_move_id=@g55e31309_new_id;
    END;
 g55e31309_continue:
 FETCH NEXT FROM g55e31309_rows INTO @g55e31309_new_id,@g55e31309_new_run_id,@g55e31309_new_state;
 END;
 CLOSE g55e31309_rows;
 DEALLOCATE g55e31309_rows;

END
/
CREATE OR ALTER TRIGGER moves_after_update ON moves AFTER UPDATE AS
BEGIN
 SET XACT_ABORT ON;
 SET NOCOUNT ON;
-- sequential_move_prefix_update_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g8d141f82_new_id nvarchar(36);
 DECLARE @g8d141f82_new_run_id nvarchar(36);
 DECLARE @g8d141f82_new_state nvarchar(9);
 DECLARE @g8d141f82_old_state nvarchar(9);
 DECLARE g8d141f82_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[id],i.[run_id],i.[state],d.[state] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id]);
 OPEN g8d141f82_rows;
 FETCH NEXT FROM g8d141f82_rows INTO @g8d141f82_new_id,@g8d141f82_new_run_id,@g8d141f82_new_state,@g8d141f82_old_state;
 WHILE @@FETCH_STATUS=0 BEGIN
IF NOT ((CONVERT(varbinary(max),@g8d141f82_new_state)=CONVERT(varbinary(max),@g8d141f82_old_state) OR (@g8d141f82_new_state IS NULL AND @g8d141f82_old_state IS NULL))) BEGIN
IF 1=0 BEGIN
        UPDATE agent_run_sequential_move_prefixes SET move_count=move_count+1,last_move_id=@g8d141f82_new_id,last_move_state=@g8d141f82_new_state
            WHERE run_id=@g8d141f82_new_run_id;
    END ELSE BEGIN
        UPDATE agent_run_sequential_move_prefixes SET last_move_state=@g8d141f82_new_state
            WHERE run_id=@g8d141f82_new_run_id AND last_move_id=@g8d141f82_new_id;
    END;
END;
 g8d141f82_continue:
 FETCH NEXT FROM g8d141f82_rows INTO @g8d141f82_new_id,@g8d141f82_new_run_id,@g8d141f82_new_state,@g8d141f82_old_state;
 END;
 CLOSE g8d141f82_rows;
 DEALLOCATE g8d141f82_rows;

END
/
CREATE OR ALTER TRIGGER conversation_relevance_messages_after_insert ON conversation_relevance_messages AFTER INSERT AS
BEGIN
 SET XACT_ABORT ON;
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
CREATE OR ALTER TRIGGER conversation_relevance_messages_after_update ON conversation_relevance_messages AFTER UPDATE AS
BEGIN
 SET XACT_ABORT ON;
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
CREATE OR ALTER TRIGGER events_after_insert ON events AFTER INSERT AS
BEGIN
 SET XACT_ABORT ON;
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
CREATE OR ALTER TRIGGER relevance_host_projection_coordination_after_insert ON relevance_host_projection_coordination AFTER INSERT AS
BEGIN
 SET XACT_ABORT ON;
 SET NOCOUNT ON;
-- relevance_projection_source_guard_insert
 SET NOCOUNT ON;
DECLARE @gc93a9949_new_authorization_json nvarchar(max);
 DECLARE @gc93a9949_new_coordination_sequence BIGINT;
 DECLARE @gc93a9949_new_lifecycle_state nvarchar(32);
 DECLARE @gc93a9949_new_provider_id nvarchar(max);
 DECLARE @gc93a9949_new_provider_plugin_id nvarchar(max);
 DECLARE @gc93a9949_new_source_authority_id nvarchar(max);
 DECLARE @gc93a9949_new_source_corpus_id nvarchar(max);
 DECLARE @gc93a9949_new_target_corpus_revision BIGINT;
 DECLARE @gc93a9949_new_target_generation BIGINT;
 DECLARE @gc93a9949_valid BIGINT;
 DECLARE gc93a9949_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[authorization_json],i.[coordination_sequence],i.[lifecycle_state],i.[provider_id],i.[provider_plugin_id],i.[source_authority_id],i.[source_corpus_id],i.[target_corpus_revision],i.[target_generation] FROM inserted i;
 OPEN gc93a9949_rows;
 FETCH NEXT FROM gc93a9949_rows INTO @gc93a9949_new_authorization_json,@gc93a9949_new_coordination_sequence,@gc93a9949_new_lifecycle_state,@gc93a9949_new_provider_id,@gc93a9949_new_provider_plugin_id,@gc93a9949_new_source_authority_id,@gc93a9949_new_source_corpus_id,@gc93a9949_new_target_corpus_revision,@gc93a9949_new_target_generation;
 WHILE @@FETCH_STATUS=0 BEGIN

    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF @@ROWCOUNT<>1 BEGIN THROW 50030,'Relevance writer is unavailable',1; END;
    SELECT @gc93a9949_valid=COUNT(*) WHERE
        NOT ((EXISTS ( SELECT 1 FROM relevance_host_projection_coordination predecessor WHERE
        (CASE WHEN CONVERT(varbinary(max),predecessor.source_authority_id)=CONVERT(varbinary(max),@gc93a9949_new_source_authority_id) THEN 0 WHEN predecessor.source_authority_id IS NULL OR @gc93a9949_new_source_authority_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),predecessor.source_corpus_id)=CONVERT(varbinary(max),@gc93a9949_new_source_corpus_id) THEN 0 WHEN predecessor.source_corpus_id IS NULL OR @gc93a9949_new_source_corpus_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(predecessor.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(predecessor.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(predecessor.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(predecessor.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),predecessor.provider_id)=CONVERT(varbinary(max),@gc93a9949_new_provider_id) THEN 0 WHEN predecessor.provider_id IS NULL OR @gc93a9949_new_provider_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),predecessor.provider_plugin_id)=CONVERT(varbinary(max),@gc93a9949_new_provider_plugin_id) THEN 0 WHEN predecessor.provider_plugin_id IS NULL OR @gc93a9949_new_provider_plugin_id IS NULL THEN NULL ELSE 1 END)=0 AND predecessor.target_generation >=
        @gc93a9949_new_target_generation AND predecessor.coordination_sequence < @gc93a9949_new_coordination_sequence ) OR NOT ( (
        (CASE ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'base_generation') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'base_generation') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END) = 'null' AND
        (CASE ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END) = 'null'
        AND (CASE ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.target_generation',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.target_generation',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END) = 'null' ) OR ( (CASE ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'base_generation') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'base_generation') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END) = 'object' AND (SELECT COUNT(*) FROM OPENJSON(@gc93a9949_new_authorization_json,N'$.base_generation') AS base_members) = 11 AND
        (CASE ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END) =
        'string' AND (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.target_generation',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.target_generation',N'base_generation_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$',N'base_generation_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.target_generation',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.target_generation',N'base_generation_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$',N'base_generation_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0
        AND (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'projection_space_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'projection_space_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.target_generation',N'projection_space_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.target_generation',N'projection_space_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'projection_space_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'projection_space_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.target_generation',N'projection_space_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.target_generation',N'projection_space_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'generation',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))) < @gc93a9949_new_target_generation AND (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'indexed_through_revision',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))) <=
        @gc93a9949_new_target_corpus_revision AND EXISTS ( SELECT 1 FROM relevance_host_projection_coordination base
        WHERE (CASE WHEN CONVERT(varbinary(max),base.job_id)=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'job_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'job_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN base.job_id IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'job_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'job_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND base.lifecycle_state = 'promoted' AND
        base.readiness_state = 'ready' AND base.coverage_state = 'complete' AND base.inflight_operation_id IS NULL
        AND (CASE WHEN CONVERT(varbinary(max),base.source_authority_id)=CONVERT(varbinary(max),@gc93a9949_new_source_authority_id) THEN 0 WHEN base.source_authority_id IS NULL OR @gc93a9949_new_source_authority_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),base.source_corpus_id)=CONVERT(varbinary(max),@gc93a9949_new_source_corpus_id) THEN 0 WHEN base.source_corpus_id IS NULL OR @gc93a9949_new_source_corpus_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(base.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(base.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(base.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(base.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),base.provider_id)=CONVERT(varbinary(max),@gc93a9949_new_provider_id) THEN 0 WHEN base.provider_id IS NULL OR @gc93a9949_new_provider_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),base.provider_plugin_id)=CONVERT(varbinary(max),@gc93a9949_new_provider_plugin_id) THEN 0 WHEN base.provider_plugin_id IS NULL OR @gc93a9949_new_provider_plugin_id IS NULL THEN NULL ELSE 1 END)=0 AND
        ([__core__].core_json_equal([__core__].core_json_fragment(base.authorization_json,N'$',N'facet_set'),[__core__].core_json_fragment(@gc93a9949_new_authorization_json,N'$',N'facet_set'))=1) AND
        (CASE WHEN CONVERT(varbinary(max),base.maintenance_route_digest)=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'maintenance_route_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'maintenance_route_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN base.maintenance_route_digest IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'maintenance_route_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'maintenance_route_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(base.authorization_json,N'$.target_generation',N'projection_space_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(base.authorization_json,N'$.target_generation',N'projection_space_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'projection_space_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'projection_space_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(base.authorization_json,N'$.target_generation',N'projection_space_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(base.authorization_json,N'$.target_generation',N'projection_space_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'projection_space_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'projection_space_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND NOT EXISTS ( SELECT 1 FROM relevance_host_projection_abandonments abandoned WHERE
        abandoned.job_id = base.job_id ) AND base.target_generation = (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'generation',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))) AND
        (CASE WHEN CONVERT(varbinary(max),base.target_generation_digest)=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'target_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'target_generation_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN base.target_generation_digest IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'target_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'target_generation_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),base.promotion_ranking_descriptor_digest)=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'ranking_descriptor_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'ranking_descriptor_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN base.promotion_ranking_descriptor_digest IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'ranking_descriptor_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'ranking_descriptor_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),base.promotion_checkpoint_digest)=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'checkpoint_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'checkpoint_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN base.promotion_checkpoint_digest IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'checkpoint_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'checkpoint_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND base.indexed_through_revision =
        (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'indexed_through_revision',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))) AND
        (CASE WHEN CONVERT(varbinary(max),base.provider_receipt_digest)=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'provider_receipt_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'provider_receipt_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN base.provider_receipt_digest IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$.base_generation',N'provider_receipt_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$.base_generation',N'provider_receipt_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 ) ) )));
    IF @gc93a9949_valid<>1 BEGIN THROW 50030,'Invalid relevance generation or base',1; END;
    SELECT @gc93a9949_valid=COUNT(*) WHERE
        NOT ((EXISTS ( SELECT 1 FROM relevance_host_projection_coordination frozen WHERE frozen.lifecycle_state =
        'outcome_unknown' AND (CASE WHEN CONVERT(varbinary(max),frozen.source_authority_id)=CONVERT(varbinary(max),@gc93a9949_new_source_authority_id) THEN 0 WHEN frozen.source_authority_id IS NULL OR @gc93a9949_new_source_authority_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),frozen.source_corpus_id)=CONVERT(varbinary(max),@gc93a9949_new_source_corpus_id) THEN 0 WHEN frozen.source_corpus_id IS NULL OR @gc93a9949_new_source_corpus_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(frozen.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(frozen.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(frozen.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(frozen.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND NOT
        EXISTS ( SELECT 1 FROM relevance_host_projection_abandonments abandoned WHERE abandoned.job_id =
        frozen.job_id ) )));
    IF @gc93a9949_valid<>1 BEGIN THROW 50030,'Uncertain index still blocks its source',1; END;
    SELECT @gc93a9949_valid=COUNT(*) WHERE
        (SELECT COUNT(*) FROM relevance_host_projection_coordination other WHERE
        (CASE WHEN CONVERT(varbinary(max),other.source_authority_id)=CONVERT(varbinary(max),@gc93a9949_new_source_authority_id) THEN 0 WHEN other.source_authority_id IS NULL OR @gc93a9949_new_source_authority_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),other.source_corpus_id)=CONVERT(varbinary(max),@gc93a9949_new_source_corpus_id) THEN 0 WHEN other.source_corpus_id IS NULL OR @gc93a9949_new_source_corpus_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(other.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(other.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(other.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(other.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND
        ((@gc93a9949_new_lifecycle_state IN ( 'active' , 'promotion_reserved' ) AND other.lifecycle_state IN ( 'active'
        , 'promotion_reserved' )) OR (@gc93a9949_new_lifecycle_state= 'promoted' AND other.lifecycle_state= 'promoted'
        )))<=1;
    IF @gc93a9949_valid<>1 BEGIN THROW 50030,'Relevance source already has a build or promoted generation',1; END;
    SELECT @gc93a9949_valid=COUNT(*) WHERE
        (SELECT COUNT(*) FROM relevance_host_projection_coordination other WHERE
        (CASE WHEN CONVERT(varbinary(max),other.source_authority_id)=CONVERT(varbinary(max),@gc93a9949_new_source_authority_id) THEN 0 WHEN other.source_authority_id IS NULL OR @gc93a9949_new_source_authority_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),other.source_corpus_id)=CONVERT(varbinary(max),@gc93a9949_new_source_corpus_id) THEN 0 WHEN other.source_corpus_id IS NULL OR @gc93a9949_new_source_corpus_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(other.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(other.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(other.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(other.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gc93a9949_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),other.provider_id)=CONVERT(varbinary(max),@gc93a9949_new_provider_id) THEN 0 WHEN other.provider_id IS NULL OR @gc93a9949_new_provider_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),other.provider_plugin_id)=CONVERT(varbinary(max),@gc93a9949_new_provider_plugin_id) THEN 0 WHEN other.provider_plugin_id IS NULL OR @gc93a9949_new_provider_plugin_id IS NULL THEN NULL ELSE 1 END)=0 AND
        other.target_generation=@gc93a9949_new_target_generation)=1;
    IF @gc93a9949_valid<>1 BEGIN THROW 50030,'Relevance source generation already exists',1; END;
 gc93a9949_continue:
 FETCH NEXT FROM gc93a9949_rows INTO @gc93a9949_new_authorization_json,@gc93a9949_new_coordination_sequence,@gc93a9949_new_lifecycle_state,@gc93a9949_new_provider_id,@gc93a9949_new_provider_plugin_id,@gc93a9949_new_source_authority_id,@gc93a9949_new_source_corpus_id,@gc93a9949_new_target_corpus_revision,@gc93a9949_new_target_generation;
 END;
 CLOSE gc93a9949_rows;
 DEALLOCATE gc93a9949_rows;

END
/
CREATE OR ALTER TRIGGER relevance_host_projection_coordination_after_update ON relevance_host_projection_coordination AFTER UPDATE AS
BEGIN
 SET XACT_ABORT ON;
 SET NOCOUNT ON;
-- relevance_projection_source_guard_update
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @gdd9bb487_new_authorization_json nvarchar(max);
 DECLARE @gdd9bb487_new_lifecycle_state nvarchar(32);
 DECLARE @gdd9bb487_new_provider_id nvarchar(max);
 DECLARE @gdd9bb487_new_provider_plugin_id nvarchar(max);
 DECLARE @gdd9bb487_new_source_authority_id nvarchar(max);
 DECLARE @gdd9bb487_new_source_corpus_id nvarchar(max);
 DECLARE @gdd9bb487_new_target_generation BIGINT;
 DECLARE @gdd9bb487_valid BIGINT;
 DECLARE gdd9bb487_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[authorization_json],i.[lifecycle_state],i.[provider_id],i.[provider_plugin_id],i.[source_authority_id],i.[source_corpus_id],i.[target_generation] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id]);
 OPEN gdd9bb487_rows;
 FETCH NEXT FROM gdd9bb487_rows INTO @gdd9bb487_new_authorization_json,@gdd9bb487_new_lifecycle_state,@gdd9bb487_new_provider_id,@gdd9bb487_new_provider_plugin_id,@gdd9bb487_new_source_authority_id,@gdd9bb487_new_source_corpus_id,@gdd9bb487_new_target_generation;
 WHILE @@FETCH_STATUS=0 BEGIN

    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF @@ROWCOUNT<>1 BEGIN THROW 50030,'Relevance writer is unavailable',1; END;
    SELECT @gdd9bb487_valid=COUNT(*) WHERE
        (SELECT COUNT(*) FROM relevance_host_projection_coordination other WHERE
        (CASE WHEN CONVERT(varbinary(max),other.source_authority_id)=CONVERT(varbinary(max),@gdd9bb487_new_source_authority_id) THEN 0 WHEN other.source_authority_id IS NULL OR @gdd9bb487_new_source_authority_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),other.source_corpus_id)=CONVERT(varbinary(max),@gdd9bb487_new_source_corpus_id) THEN 0 WHEN other.source_corpus_id IS NULL OR @gdd9bb487_new_source_corpus_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(other.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(other.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gdd9bb487_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gdd9bb487_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(other.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(other.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gdd9bb487_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gdd9bb487_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND
        ((@gdd9bb487_new_lifecycle_state IN ( 'active' , 'promotion_reserved' ) AND other.lifecycle_state IN ( 'active'
        , 'promotion_reserved' )) OR (@gdd9bb487_new_lifecycle_state= 'promoted' AND other.lifecycle_state= 'promoted'
        )))<=1;
    IF @gdd9bb487_valid<>1 BEGIN THROW 50030,'Relevance source already has a build or promoted generation',1; END;
    SELECT @gdd9bb487_valid=COUNT(*) WHERE
        (SELECT COUNT(*) FROM relevance_host_projection_coordination other WHERE
        (CASE WHEN CONVERT(varbinary(max),other.source_authority_id)=CONVERT(varbinary(max),@gdd9bb487_new_source_authority_id) THEN 0 WHEN other.source_authority_id IS NULL OR @gdd9bb487_new_source_authority_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),other.source_corpus_id)=CONVERT(varbinary(max),@gdd9bb487_new_source_corpus_id) THEN 0 WHEN other.source_corpus_id IS NULL OR @gdd9bb487_new_source_corpus_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(other.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(other.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@gdd9bb487_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gdd9bb487_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(other.authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(other.authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@gdd9bb487_new_authorization_json,N'$',N'source_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@gdd9bb487_new_authorization_json,N'$',N'source_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),other.provider_id)=CONVERT(varbinary(max),@gdd9bb487_new_provider_id) THEN 0 WHEN other.provider_id IS NULL OR @gdd9bb487_new_provider_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),other.provider_plugin_id)=CONVERT(varbinary(max),@gdd9bb487_new_provider_plugin_id) THEN 0 WHEN other.provider_plugin_id IS NULL OR @gdd9bb487_new_provider_plugin_id IS NULL THEN NULL ELSE 1 END)=0 AND
        other.target_generation=@gdd9bb487_new_target_generation)=1;
    IF @gdd9bb487_valid<>1 BEGIN THROW 50030,'Relevance source generation already exists',1; END;
 gdd9bb487_continue:
 FETCH NEXT FROM gdd9bb487_rows INTO @gdd9bb487_new_authorization_json,@gdd9bb487_new_lifecycle_state,@gdd9bb487_new_provider_id,@gdd9bb487_new_provider_plugin_id,@gdd9bb487_new_source_authority_id,@gdd9bb487_new_source_corpus_id,@gdd9bb487_new_target_generation;
 END;
 CLOSE gdd9bb487_rows;
 DEALLOCATE gdd9bb487_rows;

END
