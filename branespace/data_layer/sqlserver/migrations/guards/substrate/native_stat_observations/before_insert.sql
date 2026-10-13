CREATE TRIGGER native_stat_observations_before_insert ON native_stat_observations INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- native_stat_observation_source
 SET NOCOUNT ON;
DECLARE @g78cece7a_new_invocation_id nvarchar(255);
 DECLARE @g78cece7a_new_source_event_id nvarchar(512);
 DECLARE @g78cece7a_valid_count BIGINT;
 DECLARE g78cece7a_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[invocation_id],i.[source_event_id] FROM inserted i;
 OPEN g78cece7a_rows;
 FETCH NEXT FROM g78cece7a_rows INTO @g78cece7a_new_invocation_id,@g78cece7a_new_source_event_id;
 WHILE @@FETCH_STATUS=0 BEGIN


    SELECT @g78cece7a_valid_count=COUNT(*) FROM events e WHERE e.id=@g78cece7a_new_source_event_id
      AND e.event_type='kernel.native_stats.recorded' AND e.source='kernel.native_stats'
      AND (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(e.payload_json,N'$',N'schema_version',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)))=1
      AND (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@g78cece7a_new_invocation_id) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @g78cece7a_new_invocation_id IS NULL THEN NULL ELSE 1 END)=0;
    IF @g78cece7a_valid_count<>1 BEGIN
        THROW 50032,'Native statistic observation requires its source event',1;
    END;
 g78cece7a_continue:
 FETCH NEXT FROM g78cece7a_rows INTO @g78cece7a_new_invocation_id,@g78cece7a_new_source_event_id;
 END;
 CLOSE g78cece7a_rows;
 DEALLOCATE g78cece7a_rows;
INSERT INTO native_stat_observations ([source_event_id],[invocation_id]) SELECT [source_event_id],[invocation_id] FROM inserted;
END
/
