ALTER TABLE events ADD correlation_job_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'job_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_job_id ON events(correlation_job_id,event_type,sequence)
/
-- Rebuildable content-free watermarks, maintained in the original writer.
CREATE TABLE event_type_heads(event_type nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,sequence BIGINT NOT NULL REFERENCES events(sequence))
/
INSERT INTO event_type_heads SELECT event_type,MAX(sequence) FROM events GROUP BY event_type
/
CREATE TABLE job_event_heads(job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,job_type nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,job_type_key BINARY(32) NOT NULL,sequence BIGINT NOT NULL REFERENCES events(sequence))
/
CREATE INDEX job_event_heads_type ON job_event_heads(job_type_key,sequence DESC)
/
INSERT INTO job_event_heads SELECT j.id,j.job_type,j.job_type_key,q.sequence FROM jobs j JOIN (
SELECT CONVERT(nvarchar(36),[__core__].core_json_scalar(payload_json,N'$',N'job_id',N'1')) COLLATE Latin1_General_100_BIN2_UTF8 job_id,MAX(sequence) sequence FROM events
WHERE source='kernel.runtime' AND event_type IN ('kernel.job.created','kernel.job.state_changed')
AND [__core__].core_json_type(payload_json,N'$',N'job_id')=1
AND DATALENGTH([__core__].core_json_scalar(payload_json,N'$',N'job_id',N'1'))<=72
GROUP BY CONVERT(nvarchar(36),[__core__].core_json_scalar(payload_json,N'$',N'job_id',N'1')) COLLATE Latin1_General_100_BIN2_UTF8) q ON CONVERT(varbinary(max),q.job_id)=CONVERT(varbinary(max),j.id)
/
CREATE TRIGGER corpus_event_insert ON events AFTER INSERT AS
BEGIN
    SET XACT_ABORT ON; SET NOCOUNT ON;
    MERGE event_type_heads h USING (SELECT event_type,MAX(sequence) sequence FROM inserted GROUP BY event_type) n ON h.event_type=n.event_type
    WHEN MATCHED AND n.sequence>h.sequence THEN UPDATE SET sequence=n.sequence
    WHEN NOT MATCHED THEN INSERT(event_type,sequence) VALUES(n.event_type,n.sequence);
    MERGE job_event_heads h USING (SELECT j.id,j.job_type,j.job_type_key,q.sequence FROM jobs j JOIN (
        SELECT CONVERT(nvarchar(36),[__core__].core_json_scalar(payload_json,N'$',N'job_id',N'1')) COLLATE Latin1_General_100_BIN2_UTF8 job_id,MAX(sequence) sequence FROM inserted
        WHERE source='kernel.runtime' AND event_type IN ('kernel.job.created','kernel.job.state_changed')
        AND [__core__].core_json_type(payload_json,N'$',N'job_id')=1
        AND DATALENGTH([__core__].core_json_scalar(payload_json,N'$',N'job_id',N'1'))<=72
        GROUP BY CONVERT(nvarchar(36),[__core__].core_json_scalar(payload_json,N'$',N'job_id',N'1')) COLLATE Latin1_General_100_BIN2_UTF8) q ON CONVERT(varbinary(max),q.job_id)=CONVERT(varbinary(max),j.id)) n ON h.job_id=n.id
    WHEN MATCHED AND n.sequence>h.sequence THEN UPDATE SET sequence=n.sequence
    WHEN NOT MATCHED THEN INSERT(job_id,job_type,job_type_key,sequence) VALUES(n.id,n.job_type,n.job_type_key,n.sequence);
END
/
CREATE TRIGGER corpus_job_insert ON jobs AFTER INSERT,UPDATE AS
BEGIN
    SET XACT_ABORT ON; SET NOCOUNT ON;
    UPDATE h SET job_type=i.job_type,job_type_key=i.job_type_key FROM job_event_heads h JOIN inserted i ON h.job_id=i.id;
    INSERT INTO job_event_heads
    SELECT i.id,i.job_type,i.job_type_key,q.sequence FROM inserted i CROSS APPLY (
        SELECT MAX(e.sequence) sequence FROM events e
        WHERE e.correlation_job_id=CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),i.id))) AND e.source='kernel.runtime' AND e.event_type IN ('kernel.job.created','kernel.job.state_changed')
          AND CONVERT(varbinary(max),[__core__].core_json_scalar(e.payload_json,N'$',N'job_id',N'1'))=CONVERT(varbinary(max),i.id)
          AND [__core__].core_json_type(e.payload_json,N'$',N'job_id')=1
    ) q WHERE q.sequence IS NOT NULL AND NOT EXISTS (SELECT 1 FROM job_event_heads h WHERE h.job_id=i.id);
END
/
CREATE OR ALTER TRIGGER core_changed_b94f255c9c76b206 ON event_type_heads AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE OR ALTER TRIGGER core_changed_64e2a7b84fb479a9 ON job_event_heads AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
