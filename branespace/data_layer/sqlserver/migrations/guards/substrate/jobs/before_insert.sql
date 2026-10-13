CREATE TRIGGER jobs_before_insert ON jobs INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- memory_job_guard_ins
 SET NOCOUNT ON;
DECLARE @g3e99b5a8_new_id nvarchar(36);
 DECLARE @g3e99b5a8_new_job_type nvarchar(max);
 DECLARE @g3e99b5a8_new_payload_json nvarchar(max);
 DECLARE @g3e99b5a8_new_state nvarchar(9);
 DECLARE @g3e99b5a8_present BIGINT;
 DECLARE @g3e99b5a8_invalidated BIGINT;
 DECLARE g3e99b5a8_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[id],i.[job_type],i.[payload_json],i.[state] FROM inserted i;
 OPEN g3e99b5a8_rows;
 FETCH NEXT FROM g3e99b5a8_rows INTO @g3e99b5a8_new_id,@g3e99b5a8_new_job_type,@g3e99b5a8_new_payload_json,@g3e99b5a8_new_state;
 WHILE @@FETCH_STATUS=0 BEGIN



    IF 1=0 AND NOT (NOT ((CONVERT(varbinary(max),@g3e99b5a8_new_id)=CONVERT(varbinary(max),@g3e99b5a8_new_id) OR (@g3e99b5a8_new_id IS NULL AND @g3e99b5a8_new_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g3e99b5a8_new_job_type)=CONVERT(varbinary(max),@g3e99b5a8_new_job_type) OR (@g3e99b5a8_new_job_type IS NULL AND @g3e99b5a8_new_job_type IS NULL))) OR NOT ((CONVERT(varbinary(max),@g3e99b5a8_new_payload_json)=CONVERT(varbinary(max),@g3e99b5a8_new_payload_json) OR (@g3e99b5a8_new_payload_json IS NULL AND @g3e99b5a8_new_payload_json IS NULL))) OR NOT ((CONVERT(varbinary(max),@g3e99b5a8_new_state)=CONVERT(varbinary(max),@g3e99b5a8_new_state) OR (@g3e99b5a8_new_state IS NULL AND @g3e99b5a8_new_state IS NULL)))) BEGIN GOTO g3e99b5a8_continue; END;
    IF 1=0 BEGIN
        SELECT @g3e99b5a8_present=COUNT(*) FROM memory_revectorization_job_authorizations WHERE job_id=@g3e99b5a8_new_id;
        IF @g3e99b5a8_present>0 AND (@g3e99b5a8_new_id<>@g3e99b5a8_new_id OR (CASE WHEN CONVERT(varbinary(max),@g3e99b5a8_new_job_type)=CONVERT(varbinary(max),@g3e99b5a8_new_job_type) THEN 0 WHEN @g3e99b5a8_new_job_type IS NULL OR @g3e99b5a8_new_job_type IS NULL THEN NULL ELSE 1 END)<>0
                OR (CASE WHEN CONVERT(varbinary(max),@g3e99b5a8_new_payload_json)=CONVERT(varbinary(max),@g3e99b5a8_new_payload_json) THEN 0 WHEN @g3e99b5a8_new_payload_json IS NULL OR @g3e99b5a8_new_payload_json IS NULL THEN NULL ELSE 1 END)<>0) BEGIN
            THROW 50028,'Authorized Memory Job identity is immutable',1;
        END;
    END;
    IF @g3e99b5a8_new_state IN ('completed','failed','cancelled') BEGIN
        IF 1=1 AND (CASE WHEN CONVERT(varbinary(max),@g3e99b5a8_new_job_type)=CONVERT(varbinary(max),N'memory.revectorize.v1') THEN 0 WHEN @g3e99b5a8_new_job_type IS NULL OR 'memory.revectorize.v1' IS NULL THEN NULL ELSE 1 END)=0 BEGIN
            THROW 50028,'Memory Job cannot begin terminal',1;
        END ELSE IF 1=0 AND ((CASE WHEN CONVERT(varbinary(max),@g3e99b5a8_new_job_type)=CONVERT(varbinary(max),N'memory.revectorize.v1') THEN 0 WHEN @g3e99b5a8_new_job_type IS NULL OR 'memory.revectorize.v1' IS NULL THEN NULL ELSE 1 END)=0
                OR (CASE WHEN CONVERT(varbinary(max),@g3e99b5a8_new_job_type)=CONVERT(varbinary(max),N'memory.revectorize.v1') THEN 0 WHEN @g3e99b5a8_new_job_type IS NULL OR 'memory.revectorize.v1' IS NULL THEN NULL ELSE 1 END)=0) BEGIN
            SELECT @g3e99b5a8_invalidated=COUNT(*) FROM memory_revectorization_job_authorizations WHERE job_id=@g3e99b5a8_new_id AND state='invalidated';
            IF @g3e99b5a8_invalidated<>1 BEGIN THROW 50028,'Memory authorization must be invalidated first',1; END;
        END;
    END;
 g3e99b5a8_continue:
 FETCH NEXT FROM g3e99b5a8_rows INTO @g3e99b5a8_new_id,@g3e99b5a8_new_job_type,@g3e99b5a8_new_payload_json,@g3e99b5a8_new_state;
 END;
 CLOSE g3e99b5a8_rows;
 DEALLOCATE g3e99b5a8_rows;

 SET NOCOUNT ON;
-- jobs_relevance_projection_terminal_insert_guard
 SET NOCOUNT ON;
DECLARE @g87205435_new_job_type nvarchar(max);
 DECLARE @g87205435_new_state nvarchar(9);
 DECLARE @g87205435_valid BIGINT;
 DECLARE g87205435_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[job_type],i.[state] FROM inserted i;
 OPEN g87205435_rows;
 FETCH NEXT FROM g87205435_rows INTO @g87205435_new_job_type,@g87205435_new_state;
 WHILE @@FETCH_STATUS=0 BEGIN


    SELECT @g87205435_valid=COUNT(*) WHERE
        NOT (((CASE WHEN CONVERT(varbinary(max),@g87205435_new_job_type)=CONVERT(varbinary(max),N'relevance.projection.host_local.v1') THEN 0 WHEN @g87205435_new_job_type IS NULL OR 'relevance.projection.host_local.v1' IS NULL THEN NULL ELSE 1 END)=0 AND @g87205435_new_state IN (
        'completed' , 'failed' , 'cancelled' )));
    IF @g87205435_valid<>1 BEGIN THROW 50030,'host relevance projection Job cannot begin terminal',1; END;
 g87205435_continue:
 FETCH NEXT FROM g87205435_rows INTO @g87205435_new_job_type,@g87205435_new_state;
 END;
 CLOSE g87205435_rows;
 DEALLOCATE g87205435_rows;

INSERT INTO jobs ([id],[job_type],[job_type_key],[state],[payload_json],[created_at],[updated_at]) SELECT [id],[job_type],[job_type_key],[state],[payload_json],[created_at],[updated_at] FROM inserted;
END
/
