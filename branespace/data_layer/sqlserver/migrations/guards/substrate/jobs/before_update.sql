CREATE TRIGGER jobs_before_update ON jobs INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- memory_job_guard_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g62a72509_new_id nvarchar(36);
 DECLARE @g62a72509_new_job_type nvarchar(max);
 DECLARE @g62a72509_new_payload_json nvarchar(max);
 DECLARE @g62a72509_new_state nvarchar(9);
 DECLARE @g62a72509_old_id nvarchar(36);
 DECLARE @g62a72509_old_job_type nvarchar(max);
 DECLARE @g62a72509_old_payload_json nvarchar(max);
 DECLARE @g62a72509_old_state nvarchar(9);
 DECLARE @g62a72509_present BIGINT;
 DECLARE @g62a72509_invalidated BIGINT;
 DECLARE g62a72509_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[id],i.[job_type],i.[payload_json],i.[state],d.[id],d.[job_type],d.[payload_json],d.[state] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id]);
 OPEN g62a72509_rows;
 FETCH NEXT FROM g62a72509_rows INTO @g62a72509_new_id,@g62a72509_new_job_type,@g62a72509_new_payload_json,@g62a72509_new_state,@g62a72509_old_id,@g62a72509_old_job_type,@g62a72509_old_payload_json,@g62a72509_old_state;
 WHILE @@FETCH_STATUS=0 BEGIN



    IF 1=1 AND NOT (NOT ((CONVERT(varbinary(max),@g62a72509_new_id)=CONVERT(varbinary(max),@g62a72509_old_id) OR (@g62a72509_new_id IS NULL AND @g62a72509_old_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g62a72509_new_job_type)=CONVERT(varbinary(max),@g62a72509_old_job_type) OR (@g62a72509_new_job_type IS NULL AND @g62a72509_old_job_type IS NULL))) OR NOT ((CONVERT(varbinary(max),@g62a72509_new_payload_json)=CONVERT(varbinary(max),@g62a72509_old_payload_json) OR (@g62a72509_new_payload_json IS NULL AND @g62a72509_old_payload_json IS NULL))) OR NOT ((CONVERT(varbinary(max),@g62a72509_new_state)=CONVERT(varbinary(max),@g62a72509_old_state) OR (@g62a72509_new_state IS NULL AND @g62a72509_old_state IS NULL)))) BEGIN GOTO g62a72509_continue; END;
    IF 1=1 BEGIN
        SELECT @g62a72509_present=COUNT(*) FROM memory_revectorization_job_authorizations WHERE job_id=@g62a72509_old_id;
        IF @g62a72509_present>0 AND (@g62a72509_new_id<>@g62a72509_old_id OR (CASE WHEN CONVERT(varbinary(max),@g62a72509_new_job_type)=CONVERT(varbinary(max),@g62a72509_old_job_type) THEN 0 WHEN @g62a72509_new_job_type IS NULL OR @g62a72509_old_job_type IS NULL THEN NULL ELSE 1 END)<>0
                OR (CASE WHEN CONVERT(varbinary(max),@g62a72509_new_payload_json)=CONVERT(varbinary(max),@g62a72509_old_payload_json) THEN 0 WHEN @g62a72509_new_payload_json IS NULL OR @g62a72509_old_payload_json IS NULL THEN NULL ELSE 1 END)<>0) BEGIN
            THROW 50028,'Authorized Memory Job identity is immutable',1;
        END;
    END;
    IF @g62a72509_new_state IN ('completed','failed','cancelled') BEGIN
        IF 1=0 AND (CASE WHEN CONVERT(varbinary(max),@g62a72509_new_job_type)=CONVERT(varbinary(max),N'memory.revectorize.v1') THEN 0 WHEN @g62a72509_new_job_type IS NULL OR 'memory.revectorize.v1' IS NULL THEN NULL ELSE 1 END)=0 BEGIN
            THROW 50028,'Memory Job cannot begin terminal',1;
        END ELSE IF 1=1 AND ((CASE WHEN CONVERT(varbinary(max),@g62a72509_old_job_type)=CONVERT(varbinary(max),N'memory.revectorize.v1') THEN 0 WHEN @g62a72509_old_job_type IS NULL OR 'memory.revectorize.v1' IS NULL THEN NULL ELSE 1 END)=0
                OR (CASE WHEN CONVERT(varbinary(max),@g62a72509_new_job_type)=CONVERT(varbinary(max),N'memory.revectorize.v1') THEN 0 WHEN @g62a72509_new_job_type IS NULL OR 'memory.revectorize.v1' IS NULL THEN NULL ELSE 1 END)=0) BEGIN
            SELECT @g62a72509_invalidated=COUNT(*) FROM memory_revectorization_job_authorizations WHERE job_id=@g62a72509_old_id AND state='invalidated';
            IF @g62a72509_invalidated<>1 BEGIN THROW 50028,'Memory authorization must be invalidated first',1; END;
        END;
    END;
 g62a72509_continue:
 FETCH NEXT FROM g62a72509_rows INTO @g62a72509_new_id,@g62a72509_new_job_type,@g62a72509_new_payload_json,@g62a72509_new_state,@g62a72509_old_id,@g62a72509_old_job_type,@g62a72509_old_payload_json,@g62a72509_old_state;
 END;
 CLOSE g62a72509_rows;
 DEALLOCATE g62a72509_rows;

 SET NOCOUNT ON;
-- jobs_relevance_projection_identity_guard
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g5aac19d6_new_id nvarchar(36);
 DECLARE @g5aac19d6_new_job_type nvarchar(max);
 DECLARE @g5aac19d6_new_payload_json nvarchar(max);
 DECLARE @g5aac19d6_old_id nvarchar(36);
 DECLARE @g5aac19d6_old_job_type nvarchar(max);
 DECLARE @g5aac19d6_old_payload_json nvarchar(max);
 DECLARE @g5aac19d6_valid BIGINT;
 DECLARE g5aac19d6_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[id],i.[job_type],i.[payload_json],d.[id],d.[job_type],d.[payload_json] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id]);
 OPEN g5aac19d6_rows;
 FETCH NEXT FROM g5aac19d6_rows INTO @g5aac19d6_new_id,@g5aac19d6_new_job_type,@g5aac19d6_new_payload_json,@g5aac19d6_old_id,@g5aac19d6_old_job_type,@g5aac19d6_old_payload_json;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND NOT (NOT ((CONVERT(varbinary(max),@g5aac19d6_new_id)=CONVERT(varbinary(max),@g5aac19d6_old_id) OR (@g5aac19d6_new_id IS NULL AND @g5aac19d6_old_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g5aac19d6_new_job_type)=CONVERT(varbinary(max),@g5aac19d6_old_job_type) OR (@g5aac19d6_new_job_type IS NULL AND @g5aac19d6_old_job_type IS NULL))) OR NOT ((CONVERT(varbinary(max),@g5aac19d6_new_payload_json)=CONVERT(varbinary(max),@g5aac19d6_old_payload_json) OR (@g5aac19d6_new_payload_json IS NULL AND @g5aac19d6_old_payload_json IS NULL)))) BEGIN GOTO g5aac19d6_continue; END;
    SELECT @g5aac19d6_valid=COUNT(*) WHERE
        NOT ((EXISTS ( SELECT 1 FROM relevance_host_projection_coordination WHERE job_id = @g5aac19d6_old_id )));
    IF @g5aac19d6_valid<>1 BEGIN THROW 50030,'authorized host relevance projection Job identity is immutable',1; END;
 g5aac19d6_continue:
 FETCH NEXT FROM g5aac19d6_rows INTO @g5aac19d6_new_id,@g5aac19d6_new_job_type,@g5aac19d6_new_payload_json,@g5aac19d6_old_id,@g5aac19d6_old_job_type,@g5aac19d6_old_payload_json;
 END;
 CLOSE g5aac19d6_rows;
 DEALLOCATE g5aac19d6_rows;
-- jobs_relevance_projection_terminal_guard
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @gf280dc69_new_job_type nvarchar(max);
 DECLARE @gf280dc69_new_state nvarchar(9);
 DECLARE @gf280dc69_old_id nvarchar(36);
 DECLARE @gf280dc69_old_job_type nvarchar(max);
 DECLARE @gf280dc69_old_state nvarchar(9);
 DECLARE @gf280dc69_valid BIGINT;
 DECLARE gf280dc69_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[job_type],i.[state],d.[id],d.[job_type],d.[state] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id]);
 OPEN gf280dc69_rows;
 FETCH NEXT FROM gf280dc69_rows INTO @gf280dc69_new_job_type,@gf280dc69_new_state,@gf280dc69_old_id,@gf280dc69_old_job_type,@gf280dc69_old_state;
 WHILE @@FETCH_STATUS=0 BEGIN


    
IF NOT ((CONVERT(varbinary(max),@gf280dc69_new_state)=CONVERT(varbinary(max),@gf280dc69_old_state) OR (@gf280dc69_new_state IS NULL AND @gf280dc69_old_state IS NULL))) BEGIN
SELECT @gf280dc69_valid=COUNT(*) WHERE
        NOT ((((CASE WHEN CONVERT(varbinary(max),@gf280dc69_old_job_type)=CONVERT(varbinary(max),N'relevance.projection.host_local.v1') THEN 0 WHEN @gf280dc69_old_job_type IS NULL OR 'relevance.projection.host_local.v1' IS NULL THEN NULL ELSE 1 END)=0 OR
        (CASE WHEN CONVERT(varbinary(max),@gf280dc69_new_job_type)=CONVERT(varbinary(max),N'relevance.projection.host_local.v1') THEN 0 WHEN @gf280dc69_new_job_type IS NULL OR 'relevance.projection.host_local.v1' IS NULL THEN NULL ELSE 1 END)=0) AND @gf280dc69_new_state IN ( 'completed' ,
        'failed' , 'cancelled' ) AND NOT ( (@gf280dc69_new_state = 'completed' AND EXISTS ( SELECT 1 FROM
        relevance_host_projection_coordination WHERE job_id = @gf280dc69_old_id AND promoted_at IS NOT NULL )) OR (@gf280dc69_new_state
        IN ( 'failed' , 'cancelled' ) AND EXISTS ( SELECT 1 FROM relevance_host_projection_coordination WHERE
        job_id = @gf280dc69_old_id AND lifecycle_state = 'invalidated' )) OR (@gf280dc69_new_state = 'failed' AND EXISTS ( SELECT 1
        FROM relevance_host_projection_abandonments WHERE job_id = @gf280dc69_old_id )) )));
    IF @gf280dc69_valid<>1 BEGIN THROW 50030,'host relevance projection coordination must terminalize first',1; END;
END;
 gf280dc69_continue:
 FETCH NEXT FROM gf280dc69_rows INTO @gf280dc69_new_job_type,@gf280dc69_new_state,@gf280dc69_old_id,@gf280dc69_old_job_type,@gf280dc69_old_state;
 END;
 CLOSE gf280dc69_rows;
 DEALLOCATE gf280dc69_rows;

UPDATE target SET [job_type]=i.[job_type],[job_type_key]=i.[job_type_key],[state]=i.[state],[payload_json]=i.[payload_json],[created_at]=i.[created_at],[updated_at]=i.[updated_at] FROM jobs target JOIN inserted i ON CONVERT(varbinary(max),target.[id])=CONVERT(varbinary(max),i.[id]);
END
/
