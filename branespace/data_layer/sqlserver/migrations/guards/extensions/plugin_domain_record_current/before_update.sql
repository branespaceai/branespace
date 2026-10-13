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
