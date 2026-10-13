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
