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
