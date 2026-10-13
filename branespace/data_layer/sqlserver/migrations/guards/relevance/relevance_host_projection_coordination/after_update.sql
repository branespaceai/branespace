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
