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
CREATE TRIGGER plugin_domain_record_corpus_events_before_update ON plugin_domain_record_corpus_events INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- domain_record_corpus_events_guard_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[corpus_revision])=CONVERT(varbinary(max),d.[corpus_revision])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g47a9c066_new_source_event_sequence BIGINT;
 DECLARE @g47a9c066_valid BIGINT;
 DECLARE g47a9c066_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[source_event_sequence] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[corpus_revision])=CONVERT(varbinary(max),d.[corpus_revision]);
 OPEN g47a9c066_rows;
 FETCH NEXT FROM g47a9c066_rows INTO @g47a9c066_new_source_event_sequence;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF NOT 1=0 BEGIN THROW 50026,'Domain record corpus mappings are immutable',1; END;
    SELECT @g47a9c066_valid=COUNT(*) FROM events WHERE sequence=@g47a9c066_new_source_event_sequence AND source='kernel.domain_records';
    IF @g47a9c066_valid<>1 BEGIN THROW 50026,'Domain record corpus mapping requires its canonical event',1; END;
 g47a9c066_continue:
 FETCH NEXT FROM g47a9c066_rows INTO @g47a9c066_new_source_event_sequence;
 END;
 CLOSE g47a9c066_rows;
 DEALLOCATE g47a9c066_rows;
UPDATE target SET [source_event_sequence]=i.[source_event_sequence] FROM plugin_domain_record_corpus_events target JOIN inserted i ON CONVERT(varbinary(max),target.[corpus_revision])=CONVERT(varbinary(max),i.[corpus_revision]);
END
/
CREATE TRIGGER plugin_domain_record_current_before_insert ON plugin_domain_record_current INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- domain_record_current_shape_ins
 SET NOCOUNT ON;
DECLARE @gd77d7430_new_changed_event_at nvarchar(max);
 DECLARE @gd77d7430_new_created_event_at nvarchar(max);
 DECLARE @gd77d7430_new_declaring_plugin_id nvarchar(max);
 DECLARE @gd77d7430_new_label nvarchar(max);
 DECLARE @gd77d7430_new_record_type_id nvarchar(max);
 DECLARE @gd77d7430_new_semantic_text nvarchar(max);
 DECLARE @gd77d7430_new_stable_brane_type nvarchar(max);
 DECLARE @gd77d7430_new_summary nvarchar(max);
 DECLARE @gd77d7430_new_version_brane_type nvarchar(max);
 DECLARE gd77d7430_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[changed_event_at],i.[created_event_at],i.[declaring_plugin_id],i.[label],i.[record_type_id],i.[semantic_text],i.[stable_brane_type],i.[summary],i.[version_brane_type] FROM inserted i;
 OPEN gd77d7430_rows;
 FETCH NEXT FROM gd77d7430_rows INTO @gd77d7430_new_changed_event_at,@gd77d7430_new_created_event_at,@gd77d7430_new_declaring_plugin_id,@gd77d7430_new_label,@gd77d7430_new_record_type_id,@gd77d7430_new_semantic_text,@gd77d7430_new_stable_brane_type,@gd77d7430_new_summary,@gd77d7430_new_version_brane_type;
 WHILE @@FETCH_STATUS=0 BEGIN
IF (@gd77d7430_new_declaring_plugin_id IS NULL OR (LEN((@gd77d7430_new_declaring_plugin_id)+N'#')-1)=0 OR (CASE WHEN CONVERT(varbinary(max),@gd77d7430_new_declaring_plugin_id)=CONVERT(varbinary(max),TRIM(@gd77d7430_new_declaring_plugin_id)) THEN 0 WHEN @gd77d7430_new_declaring_plugin_id IS NULL OR TRIM(@gd77d7430_new_declaring_plugin_id) IS NULL THEN NULL ELSE 1 END)<>0)
        OR (@gd77d7430_new_record_type_id IS NULL OR (LEN((@gd77d7430_new_record_type_id)+N'#')-1)=0 OR (CASE WHEN CONVERT(varbinary(max),@gd77d7430_new_record_type_id)=CONVERT(varbinary(max),TRIM(@gd77d7430_new_record_type_id)) THEN 0 WHEN @gd77d7430_new_record_type_id IS NULL OR TRIM(@gd77d7430_new_record_type_id) IS NULL THEN NULL ELSE 1 END)<>0)
        OR (@gd77d7430_new_stable_brane_type IS NULL OR (LEN((@gd77d7430_new_stable_brane_type)+N'#')-1)=0 OR (CASE WHEN CONVERT(varbinary(max),@gd77d7430_new_stable_brane_type)=CONVERT(varbinary(max),TRIM(@gd77d7430_new_stable_brane_type)) THEN 0 WHEN @gd77d7430_new_stable_brane_type IS NULL OR TRIM(@gd77d7430_new_stable_brane_type) IS NULL THEN NULL ELSE 1 END)<>0)
        OR (@gd77d7430_new_version_brane_type IS NULL OR (LEN((@gd77d7430_new_version_brane_type)+N'#')-1)=0 OR (CASE WHEN CONVERT(varbinary(max),@gd77d7430_new_version_brane_type)=CONVERT(varbinary(max),TRIM(@gd77d7430_new_version_brane_type)) THEN 0 WHEN @gd77d7430_new_version_brane_type IS NULL OR TRIM(@gd77d7430_new_version_brane_type) IS NULL THEN NULL ELSE 1 END)<>0)
        OR (@gd77d7430_new_created_event_at IS NULL OR (LEN((@gd77d7430_new_created_event_at)+N'#')-1)=0 OR (CASE WHEN CONVERT(varbinary(max),@gd77d7430_new_created_event_at)=CONVERT(varbinary(max),TRIM(@gd77d7430_new_created_event_at)) THEN 0 WHEN @gd77d7430_new_created_event_at IS NULL OR TRIM(@gd77d7430_new_created_event_at) IS NULL THEN NULL ELSE 1 END)<>0)
        OR (@gd77d7430_new_changed_event_at IS NULL OR (LEN((@gd77d7430_new_changed_event_at)+N'#')-1)=0 OR (CASE WHEN CONVERT(varbinary(max),@gd77d7430_new_changed_event_at)=CONVERT(varbinary(max),TRIM(@gd77d7430_new_changed_event_at)) THEN 0 WHEN @gd77d7430_new_changed_event_at IS NULL OR TRIM(@gd77d7430_new_changed_event_at) IS NULL THEN NULL ELSE 1 END)<>0)
        OR (@gd77d7430_new_label IS NULL OR DATALENGTH(CONVERT(varchar(max),@gd77d7430_new_label COLLATE Latin1_General_100_BIN2_UTF8)) NOT BETWEEN 1 AND 4096)
        OR (@gd77d7430_new_summary IS NULL OR DATALENGTH(CONVERT(varchar(max),@gd77d7430_new_summary COLLATE Latin1_General_100_BIN2_UTF8))>4096)
        OR (@gd77d7430_new_semantic_text IS NULL OR DATALENGTH(CONVERT(varchar(max),@gd77d7430_new_semantic_text COLLATE Latin1_General_100_BIN2_UTF8))>2048) BEGIN
        THROW 50025,'Domain record text is invalid or exceeds its bound',1;
    END;
 gd77d7430_continue:
 FETCH NEXT FROM gd77d7430_rows INTO @gd77d7430_new_changed_event_at,@gd77d7430_new_created_event_at,@gd77d7430_new_declaring_plugin_id,@gd77d7430_new_label,@gd77d7430_new_record_type_id,@gd77d7430_new_semantic_text,@gd77d7430_new_stable_brane_type,@gd77d7430_new_summary,@gd77d7430_new_version_brane_type;
 END;
 CLOSE gd77d7430_rows;
 DEALLOCATE gd77d7430_rows;
INSERT INTO plugin_domain_record_current ([storage_key],[declaring_plugin_id],[record_type_id],[record_id],[declaration_digest],[stable_brane_type],[version_brane_type],[revision],[current_version_brane_id],[content_object_id],[lifecycle_state],[label],[summary],[semantic_text],[created_event_id],[created_event_sequence],[created_event_at],[changed_event_id],[changed_event_sequence],[changed_event_at]) SELECT [storage_key],[declaring_plugin_id],[record_type_id],[record_id],[declaration_digest],[stable_brane_type],[version_brane_type],[revision],[current_version_brane_id],[content_object_id],[lifecycle_state],[label],[summary],[semantic_text],[created_event_id],[created_event_sequence],[created_event_at],[changed_event_id],[changed_event_sequence],[changed_event_at] FROM inserted;
END
/
CREATE TRIGGER plugin_domain_record_current_before_update ON plugin_domain_record_current INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- domain_record_current_shape_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[storage_key])=CONVERT(varbinary(max),d.[storage_key])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g8604104a_new_changed_event_at nvarchar(max);
 DECLARE @g8604104a_new_created_event_at nvarchar(max);
 DECLARE @g8604104a_new_declaring_plugin_id nvarchar(max);
 DECLARE @g8604104a_new_label nvarchar(max);
 DECLARE @g8604104a_new_record_type_id nvarchar(max);
 DECLARE @g8604104a_new_semantic_text nvarchar(max);
 DECLARE @g8604104a_new_stable_brane_type nvarchar(max);
 DECLARE @g8604104a_new_summary nvarchar(max);
 DECLARE @g8604104a_new_version_brane_type nvarchar(max);
 DECLARE g8604104a_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[changed_event_at],i.[created_event_at],i.[declaring_plugin_id],i.[label],i.[record_type_id],i.[semantic_text],i.[stable_brane_type],i.[summary],i.[version_brane_type] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[storage_key])=CONVERT(varbinary(max),d.[storage_key]);
 OPEN g8604104a_rows;
 FETCH NEXT FROM g8604104a_rows INTO @g8604104a_new_changed_event_at,@g8604104a_new_created_event_at,@g8604104a_new_declaring_plugin_id,@g8604104a_new_label,@g8604104a_new_record_type_id,@g8604104a_new_semantic_text,@g8604104a_new_stable_brane_type,@g8604104a_new_summary,@g8604104a_new_version_brane_type;
 WHILE @@FETCH_STATUS=0 BEGIN
IF (@g8604104a_new_declaring_plugin_id IS NULL OR (LEN((@g8604104a_new_declaring_plugin_id)+N'#')-1)=0 OR (CASE WHEN CONVERT(varbinary(max),@g8604104a_new_declaring_plugin_id)=CONVERT(varbinary(max),TRIM(@g8604104a_new_declaring_plugin_id)) THEN 0 WHEN @g8604104a_new_declaring_plugin_id IS NULL OR TRIM(@g8604104a_new_declaring_plugin_id) IS NULL THEN NULL ELSE 1 END)<>0)
        OR (@g8604104a_new_record_type_id IS NULL OR (LEN((@g8604104a_new_record_type_id)+N'#')-1)=0 OR (CASE WHEN CONVERT(varbinary(max),@g8604104a_new_record_type_id)=CONVERT(varbinary(max),TRIM(@g8604104a_new_record_type_id)) THEN 0 WHEN @g8604104a_new_record_type_id IS NULL OR TRIM(@g8604104a_new_record_type_id) IS NULL THEN NULL ELSE 1 END)<>0)
        OR (@g8604104a_new_stable_brane_type IS NULL OR (LEN((@g8604104a_new_stable_brane_type)+N'#')-1)=0 OR (CASE WHEN CONVERT(varbinary(max),@g8604104a_new_stable_brane_type)=CONVERT(varbinary(max),TRIM(@g8604104a_new_stable_brane_type)) THEN 0 WHEN @g8604104a_new_stable_brane_type IS NULL OR TRIM(@g8604104a_new_stable_brane_type) IS NULL THEN NULL ELSE 1 END)<>0)
        OR (@g8604104a_new_version_brane_type IS NULL OR (LEN((@g8604104a_new_version_brane_type)+N'#')-1)=0 OR (CASE WHEN CONVERT(varbinary(max),@g8604104a_new_version_brane_type)=CONVERT(varbinary(max),TRIM(@g8604104a_new_version_brane_type)) THEN 0 WHEN @g8604104a_new_version_brane_type IS NULL OR TRIM(@g8604104a_new_version_brane_type) IS NULL THEN NULL ELSE 1 END)<>0)
        OR (@g8604104a_new_created_event_at IS NULL OR (LEN((@g8604104a_new_created_event_at)+N'#')-1)=0 OR (CASE WHEN CONVERT(varbinary(max),@g8604104a_new_created_event_at)=CONVERT(varbinary(max),TRIM(@g8604104a_new_created_event_at)) THEN 0 WHEN @g8604104a_new_created_event_at IS NULL OR TRIM(@g8604104a_new_created_event_at) IS NULL THEN NULL ELSE 1 END)<>0)
        OR (@g8604104a_new_changed_event_at IS NULL OR (LEN((@g8604104a_new_changed_event_at)+N'#')-1)=0 OR (CASE WHEN CONVERT(varbinary(max),@g8604104a_new_changed_event_at)=CONVERT(varbinary(max),TRIM(@g8604104a_new_changed_event_at)) THEN 0 WHEN @g8604104a_new_changed_event_at IS NULL OR TRIM(@g8604104a_new_changed_event_at) IS NULL THEN NULL ELSE 1 END)<>0)
        OR (@g8604104a_new_label IS NULL OR DATALENGTH(CONVERT(varchar(max),@g8604104a_new_label COLLATE Latin1_General_100_BIN2_UTF8)) NOT BETWEEN 1 AND 4096)
        OR (@g8604104a_new_summary IS NULL OR DATALENGTH(CONVERT(varchar(max),@g8604104a_new_summary COLLATE Latin1_General_100_BIN2_UTF8))>4096)
        OR (@g8604104a_new_semantic_text IS NULL OR DATALENGTH(CONVERT(varchar(max),@g8604104a_new_semantic_text COLLATE Latin1_General_100_BIN2_UTF8))>2048) BEGIN
        THROW 50025,'Domain record text is invalid or exceeds its bound',1;
    END;
 g8604104a_continue:
 FETCH NEXT FROM g8604104a_rows INTO @g8604104a_new_changed_event_at,@g8604104a_new_created_event_at,@g8604104a_new_declaring_plugin_id,@g8604104a_new_label,@g8604104a_new_record_type_id,@g8604104a_new_semantic_text,@g8604104a_new_stable_brane_type,@g8604104a_new_summary,@g8604104a_new_version_brane_type;
 END;
 CLOSE g8604104a_rows;
 DEALLOCATE g8604104a_rows;
UPDATE target SET [declaring_plugin_id]=i.[declaring_plugin_id],[record_type_id]=i.[record_type_id],[record_id]=i.[record_id],[declaration_digest]=i.[declaration_digest],[stable_brane_type]=i.[stable_brane_type],[version_brane_type]=i.[version_brane_type],[revision]=i.[revision],[current_version_brane_id]=i.[current_version_brane_id],[content_object_id]=i.[content_object_id],[lifecycle_state]=i.[lifecycle_state],[label]=i.[label],[summary]=i.[summary],[semantic_text]=i.[semantic_text],[created_event_id]=i.[created_event_id],[created_event_sequence]=i.[created_event_sequence],[created_event_at]=i.[created_event_at],[changed_event_id]=i.[changed_event_id],[changed_event_sequence]=i.[changed_event_sequence],[changed_event_at]=i.[changed_event_at] FROM plugin_domain_record_current target JOIN inserted i ON CONVERT(varbinary(max),target.[storage_key])=CONVERT(varbinary(max),i.[storage_key]);
END
/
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
CREATE TRIGGER relevance_host_projection_abandonments_before_delete ON relevance_host_projection_abandonments INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- relevance_projection_abandonment_no_delete
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;


    THROW 50030,'index abandonment is retained',1;
DELETE target FROM relevance_host_projection_abandonments target JOIN deleted d ON CONVERT(varbinary(max),target.[job_id])=CONVERT(varbinary(max),d.[job_id]);
END
/
CREATE TRIGGER relevance_host_projection_abandonments_before_insert ON relevance_host_projection_abandonments INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- relevance_projection_abandonment_fact_guard
 SET NOCOUNT ON;
DECLARE @gfea9e402_new_event_id nvarchar(512);
 DECLARE @gfea9e402_new_job_id nvarchar(36);
 DECLARE @gfea9e402_new_provider_receipt_digest nvarchar(71);
 DECLARE @gfea9e402_new_provider_runtime_artifact_digest nvarchar(71);
 DECLARE @gfea9e402_new_request_digest nvarchar(71);
 DECLARE @gfea9e402_valid BIGINT;
 DECLARE gfea9e402_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[event_id],i.[job_id],i.[provider_receipt_digest],i.[provider_runtime_artifact_digest],i.[request_digest] FROM inserted i;
 OPEN gfea9e402_rows;
 FETCH NEXT FROM gfea9e402_rows INTO @gfea9e402_new_event_id,@gfea9e402_new_job_id,@gfea9e402_new_provider_receipt_digest,@gfea9e402_new_provider_runtime_artifact_digest,@gfea9e402_new_request_digest;
 WHILE @@FETCH_STATUS=0 BEGIN


    SELECT @gfea9e402_valid=COUNT(*) WHERE
        NOT ((NOT EXISTS ( SELECT 1 FROM events JOIN relevance_host_projection_coordination coordination ON
        coordination.job_id = @gfea9e402_new_job_id WHERE events.id = @gfea9e402_new_event_id AND events.event_type =
        'kernel.relevance.projection.abandoned' AND events.source = 'kernel.relevance.projection_maintenance' AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'job_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'job_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@gfea9e402_new_job_id) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'job_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'job_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @gfea9e402_new_job_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'authorization_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'authorization_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),coordination.authorization_digest) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'authorization_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'authorization_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR coordination.authorization_digest IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'operation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'operation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),coordination.inflight_operation_id) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'operation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'operation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR coordination.inflight_operation_id IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'target_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'target_generation_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),coordination.target_generation_digest) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'target_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'target_generation_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR coordination.target_generation_digest IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'request_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'request_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@gfea9e402_new_request_digest) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'request_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'request_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @gfea9e402_new_request_digest IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'provider_receipt_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'provider_receipt_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@gfea9e402_new_provider_receipt_digest) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'provider_receipt_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'provider_receipt_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @gfea9e402_new_provider_receipt_digest IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'provider_runtime_artifact_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'provider_runtime_artifact_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@gfea9e402_new_provider_runtime_artifact_digest) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(events.payload_json,N'$',N'provider_runtime_artifact_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(events.payload_json,N'$',N'provider_runtime_artifact_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @gfea9e402_new_provider_runtime_artifact_digest IS NULL THEN NULL ELSE 1 END)=0
        AND coordination.lifecycle_state = 'outcome_unknown' )));
    IF @gfea9e402_valid<>1 BEGIN THROW 50030,'index abandonment requires the exact canonical fact',1; END;
 gfea9e402_continue:
 FETCH NEXT FROM gfea9e402_rows INTO @gfea9e402_new_event_id,@gfea9e402_new_job_id,@gfea9e402_new_provider_receipt_digest,@gfea9e402_new_provider_runtime_artifact_digest,@gfea9e402_new_request_digest;
 END;
 CLOSE gfea9e402_rows;
 DEALLOCATE gfea9e402_rows;
INSERT INTO relevance_host_projection_abandonments ([job_id],[event_id],[request_digest],[provider_receipt_digest],[provider_runtime_artifact_digest]) SELECT [job_id],[event_id],[request_digest],[provider_receipt_digest],[provider_runtime_artifact_digest] FROM inserted;
END
/
CREATE TRIGGER relevance_host_projection_abandonments_before_update ON relevance_host_projection_abandonments INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- relevance_projection_abandonment_immutable
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;


    THROW 50030,'index abandonment is immutable',1;
UPDATE target SET [event_id]=i.[event_id],[request_digest]=i.[request_digest],[provider_receipt_digest]=i.[provider_receipt_digest],[provider_runtime_artifact_digest]=i.[provider_runtime_artifact_digest] FROM relevance_host_projection_abandonments target JOIN inserted i ON CONVERT(varbinary(max),target.[job_id])=CONVERT(varbinary(max),i.[job_id]);
END
/
CREATE TRIGGER relevance_host_projection_coordination_after_insert ON relevance_host_projection_coordination AFTER INSERT AS
BEGIN
 SET XACT_ABORT OFF;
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
CREATE TRIGGER relevance_host_projection_coordination_after_update ON relevance_host_projection_coordination AFTER UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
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
/
CREATE TRIGGER relevance_host_projection_coordination_before_delete ON relevance_host_projection_coordination INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- relevance_projection_no_delete
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;


    THROW 50030,'host relevance projection coordination is durable',1;
DELETE target FROM relevance_host_projection_coordination target JOIN deleted d ON CONVERT(varbinary(max),target.[job_id])=CONVERT(varbinary(max),d.[job_id]);
END
/
