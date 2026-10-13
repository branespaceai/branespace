CREATE TRIGGER native_stat_values_before_insert ON native_stat_values INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- native_stat_value_source
 SET NOCOUNT ON;
DECLARE @gcad4406a_new_metric_id nvarchar(255);
 DECLARE @gcad4406a_new_source_event_id nvarchar(512);
 DECLARE @gcad4406a_new_value BIGINT;
 DECLARE @gcad4406a_valid_count BIGINT;
 DECLARE gcad4406a_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[metric_id],i.[source_event_id],i.[value] FROM inserted i;
 OPEN gcad4406a_rows;
 FETCH NEXT FROM gcad4406a_rows INTO @gcad4406a_new_metric_id,@gcad4406a_new_source_event_id,@gcad4406a_new_value;
 WHILE @@FETCH_STATUS=0 BEGIN


    SELECT @gcad4406a_valid_count=COUNT(*) FROM events e
    JOIN native_stat_metrics d ON d.metric_id=@gcad4406a_new_metric_id
    WHERE e.id=@gcad4406a_new_source_event_id AND d.numeric_kind='integer' AND @gcad4406a_new_value=ROUND(@gcad4406a_new_value,0,1)
      AND CASE @gcad4406a_new_metric_id
        WHEN 'ai.tokens.input' THEN (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(e.payload_json,N'$.metrics',N'ai.tokens.input',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)))
        WHEN 'ai.tokens.output' THEN (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(e.payload_json,N'$.metrics',N'ai.tokens.output',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)))
      END=@gcad4406a_new_value
      AND REGEXP_LIKE(CASE @gcad4406a_new_metric_id
        WHEN 'ai.tokens.input' THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.metrics',N'ai.tokens.input') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$.metrics',N'ai.tokens.input',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=128 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.metrics',N'ai.tokens.input') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$.metrics',N'ai.tokens.input',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)
        WHEN 'ai.tokens.output' THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.metrics',N'ai.tokens.output') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$.metrics',N'ai.tokens.output',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=128 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.metrics',N'ai.tokens.output') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('NULL','ARRAY','OBJECT') THEN (([__core__].core_json_scalar(e.payload_json,N'$.metrics',N'ai.tokens.output',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)
      END,'^(0|[1-9][0-9]*)$','c');
    IF @gcad4406a_valid_count<>1 BEGIN
        THROW 50032,'Native statistic value differs from its source event',1;
    END;
 gcad4406a_continue:
 FETCH NEXT FROM gcad4406a_rows INTO @gcad4406a_new_metric_id,@gcad4406a_new_source_event_id,@gcad4406a_new_value;
 END;
 CLOSE gcad4406a_rows;
 DEALLOCATE gcad4406a_rows;
INSERT INTO native_stat_values ([source_event_id],[metric_id],[value]) SELECT [source_event_id],[metric_id],[value] FROM inserted;
END
/
