-- Rebuildable content-free watermarks; canonical events remain truth.

CREATE TABLE event_type_heads(event_type VARCHAR2(512 CHAR) PRIMARY KEY,sequence NUMBER(19) NOT NULL REFERENCES events(sequence))
/
INSERT INTO event_type_heads SELECT event_type,MAX(sequence) FROM events GROUP BY event_type
/
CREATE TABLE job_event_heads(job_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES jobs(id),job_type CLOB NOT NULL,job_type_key RAW(32) NOT NULL,sequence NUMBER(19) NOT NULL REFERENCES events(sequence))
/
CREATE INDEX job_event_heads_type ON job_event_heads(job_type_key,sequence DESC)
/
INSERT INTO job_event_heads SELECT j.id,j.job_type,j.job_type_key,q.sequence FROM jobs j JOIN (
SELECT JSON_VALUE(payload_json,'$.job_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) job_id,MAX(sequence) sequence FROM events
WHERE source='kernel.runtime' AND event_type IN ('kernel.job.created','kernel.job.state_changed') GROUP BY JSON_VALUE(payload_json,'$.job_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR)) q ON q.job_id=j.id
/
CREATE TRIGGER corpus_event_insert AFTER INSERT ON events FOR EACH ROW
BEGIN
    MERGE INTO event_type_heads h USING (SELECT :NEW.event_type event_type,:NEW.sequence sequence FROM dual) n ON (h.event_type=n.event_type)
    WHEN MATCHED THEN UPDATE SET h.sequence=GREATEST(h.sequence,n.sequence)
    WHEN NOT MATCHED THEN INSERT(event_type,sequence) VALUES(n.event_type,n.sequence);
    IF :NEW.source='kernel.runtime' AND :NEW.event_type IN ('kernel.job.created','kernel.job.state_changed') THEN
        MERGE INTO job_event_heads h USING (SELECT id,job_type,job_type_key,:NEW.sequence sequence FROM jobs
            WHERE id=JSON_VALUE(:NEW.payload_json,'$.job_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR)) n ON (h.job_id=n.id)
        WHEN MATCHED THEN UPDATE SET h.sequence=GREATEST(h.sequence,n.sequence)
        WHEN NOT MATCHED THEN INSERT(job_id,job_type,job_type_key,sequence) VALUES(n.id,n.job_type,n.job_type_key,n.sequence);
    END IF;
END;
/
CREATE TRIGGER corpus_job_insert AFTER INSERT ON jobs FOR EACH ROW
BEGIN
    INSERT INTO job_event_heads SELECT :NEW.id,:NEW.job_type,:NEW.job_type_key,MAX(sequence) FROM events
    WHERE (CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.job_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.job_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END) IN (:NEW.id,'?') AND JSON_VALUE(payload_json,'$.job_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR)=:NEW.id AND source='kernel.runtime'
      AND event_type IN ('kernel.job.created','kernel.job.state_changed') HAVING MAX(sequence) IS NOT NULL;
END;
/
CREATE TRIGGER corpus_job_update AFTER UPDATE ON jobs FOR EACH ROW
BEGIN UPDATE job_event_heads SET job_type=:NEW.job_type,job_type_key=:NEW.job_type_key WHERE job_id=:NEW.id; END;
/
CREATE TRIGGER corpus_job_delete BEFORE DELETE ON jobs FOR EACH ROW
BEGIN DELETE FROM job_event_heads WHERE job_id=:OLD.id; END;
/
CREATE TRIGGER ORACLE_CHANGED_B94F255C9C76 BEFORE INSERT OR UPDATE OR DELETE ON event_type_heads
BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_64E2A7B84FB4 BEFORE INSERT OR UPDATE OR DELETE ON job_event_heads
BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
