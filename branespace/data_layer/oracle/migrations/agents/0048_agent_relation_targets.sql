-- Canonical single-Move relation candidates, including orphan event facts.
CREATE TABLE agent_relation_targets(target_id VARCHAR2(36 BYTE) NOT NULL,event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),PRIMARY KEY(target_id,event_sequence))
/
INSERT INTO agent_relation_targets
SELECT DISTINCT q.target_id,e.sequence FROM events e,JSON_TABLE(e.payload_json,'$.participants[*]' COLUMNS(target_id VARCHAR2(36) PATH '$.target_id.stringOnly()' NULL ON ERROR)) q
WHERE e.event_type='kernel.relation.created' AND (JSON_VALUE(payload_json,'$.relation_type.stringOnly()' RETURNING VARCHAR2(128) NULL ON ERROR)='core.move.attempted_model_inference' OR payload_json IS NOT JSON WITH UNIQUE KEYS) AND q.target_id IS NOT NULL
UNION SELECT '?',sequence FROM events WHERE event_type='kernel.relation.created' AND payload_json IS NOT JSON WITH UNIQUE KEYS
/
CREATE TRIGGER agent_relation_target_insert AFTER INSERT ON events FOR EACH ROW
BEGIN
 IF :NEW.event_type='kernel.relation.created' THEN
  INSERT INTO agent_relation_targets
  SELECT DISTINCT q.target_id,:NEW.sequence
  FROM JSON_TABLE(:NEW.payload_json,'$.participants[*]' COLUMNS(target_id VARCHAR2(36) PATH '$.target_id.stringOnly()' NULL ON ERROR)) q
  WHERE q.target_id IS NOT NULL AND :NEW.payload_json IS JSON WITH UNIQUE KEYS
  AND JSON_VALUE(:NEW.payload_json,'$.relation_type.stringOnly()' RETURNING VARCHAR2(128) NULL ON ERROR)='core.move.attempted_model_inference'
  UNION SELECT '?',:NEW.sequence FROM dual WHERE :NEW.payload_json IS NOT JSON WITH UNIQUE KEYS;
 END IF;
END;
/
CREATE TRIGGER ORACLE_CHANGED_B59EE1027E40 BEFORE INSERT OR UPDATE OR DELETE ON agent_relation_targets BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/

-- Duplicate-preserving candidates for Job invocation uniqueness.
CREATE TABLE agent_job_invocations(invocation_id VARCHAR2(512 BYTE) NOT NULL,job_id VARCHAR2(36 BYTE) NOT NULL REFERENCES jobs(id),PRIMARY KEY(invocation_id,job_id))
/
CREATE INDEX agent_job_invocations_job ON agent_job_invocations(job_id)
/
INSERT INTO agent_job_invocations SELECT CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN JSON_VALUE(payload_json,'$.agent_run_invocation_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR) ELSE '?' END,id FROM jobs WHERE CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN JSON_VALUE(payload_json,'$.agent_run_invocation_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR) ELSE '?' END IS NOT NULL
/
CREATE TRIGGER agent_job_invocation_insert AFTER INSERT OR UPDATE ON jobs FOR EACH ROW BEGIN
 IF UPDATING THEN DELETE FROM agent_job_invocations WHERE job_id=:OLD.id; END IF;
 INSERT INTO agent_job_invocations SELECT CASE WHEN :NEW.payload_json IS JSON WITH UNIQUE KEYS THEN JSON_VALUE(:NEW.payload_json,'$.agent_run_invocation_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR) ELSE '?' END,:NEW.id FROM dual WHERE CASE WHEN :NEW.payload_json IS JSON WITH UNIQUE KEYS THEN JSON_VALUE(:NEW.payload_json,'$.agent_run_invocation_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR) ELSE '?' END IS NOT NULL;
END;
/
CREATE TRIGGER agent_job_invocation_delete BEFORE DELETE ON jobs FOR EACH ROW BEGIN DELETE FROM agent_job_invocations WHERE job_id=:OLD.id; END;
/
CREATE TRIGGER ORACLE_CHANGED_EC64C10D2131 BEFORE INSERT OR UPDATE OR DELETE ON agent_job_invocations BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
