-- Canonical single-Move relation candidates, including orphan event facts.
CREATE TABLE agent_relation_targets(target_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,event_sequence BIGINT NOT NULL REFERENCES events(sequence),PRIMARY KEY(target_id,event_sequence))
/
INSERT INTO agent_relation_targets SELECT DISTINCT CONVERT(nvarchar(36),i.value),e.sequence FROM events e CROSS APPLY OPENJSON(e.payload_json) root
CROSS APPLY OPENJSON(CASE WHEN root.type=4 THEN root.value ELSE N'[]' END) p
CROSS APPLY OPENJSON(CASE WHEN p.type=5 THEN p.value ELSE N'{}' END) i
WHERE e.event_type='kernel.relation.created' AND EXISTS (SELECT 1 FROM OPENJSON(e.payload_json) k WHERE k.[key]=N'relation_type' AND k.value=N'core.move.attempted_model_inference')
AND root.[key]=N'participants' AND i.[key]=N'target_id' AND i.type=1 AND DATALENGTH(i.value)<=72
/
CREATE TRIGGER agent_relation_target_insert ON events AFTER INSERT AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; INSERT INTO agent_relation_targets SELECT DISTINCT CONVERT(nvarchar(36),i.value),e.sequence FROM inserted e CROSS APPLY OPENJSON(e.payload_json) root
CROSS APPLY OPENJSON(CASE WHEN root.type=4 THEN root.value ELSE N'[]' END) p
CROSS APPLY OPENJSON(CASE WHEN p.type=5 THEN p.value ELSE N'{}' END) i
WHERE e.event_type='kernel.relation.created' AND EXISTS (SELECT 1 FROM OPENJSON(e.payload_json) k WHERE k.[key]=N'relation_type' AND k.value=N'core.move.attempted_model_inference')
AND root.[key]=N'participants' AND i.[key]=N'target_id' AND i.type=1 AND DATALENGTH(i.value)<=72; END
/
CREATE OR ALTER TRIGGER core_changed_3fd25413b7890586 ON agent_relation_targets AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/

-- Duplicate-preserving candidates for Job invocation uniqueness.
CREATE TABLE agent_job_invocations(invocation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,PRIMARY KEY(invocation_id,job_id))
/
CREATE INDEX agent_job_invocations_job ON agent_job_invocations(job_id)
/
INSERT INTO agent_job_invocations SELECT DISTINCT CONVERT(nvarchar(512),k.value),j.id FROM jobs j CROSS APPLY OPENJSON(j.payload_json) k WHERE k.[key]=N'agent_run_invocation_id' AND DATALENGTH(k.[key])=46 AND k.type=1 AND DATALENGTH(k.value)<=1024
/
CREATE TRIGGER agent_job_invocation_insert ON jobs AFTER INSERT,UPDATE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; DELETE FROM agent_job_invocations WHERE job_id IN (SELECT id FROM deleted); INSERT INTO agent_job_invocations SELECT DISTINCT CONVERT(nvarchar(512),k.value),j.id FROM inserted j CROSS APPLY OPENJSON(j.payload_json) k WHERE k.[key]=N'agent_run_invocation_id' AND DATALENGTH(k.[key])=46 AND k.type=1 AND DATALENGTH(k.value)<=1024; END
/
CREATE OR ALTER TRIGGER core_changed_db5cc9f100f89d1f ON agent_job_invocations AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
