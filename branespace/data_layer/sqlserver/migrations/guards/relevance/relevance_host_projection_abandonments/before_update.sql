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
