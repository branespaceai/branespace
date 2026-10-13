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
