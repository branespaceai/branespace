ALTER TABLE events ADD COLUMN correlation_job_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.job_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.job_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_job_id ON events(correlation_job_id,event_type,sequence)
/
-- Rebuildable content-free watermarks; canonical events remain truth.

CREATE TABLE event_type_heads(event_type VARCHAR(512) COLLATE utf8mb4_0900_bin PRIMARY KEY,sequence BIGINT NOT NULL,FOREIGN KEY(sequence) REFERENCES events(sequence))
/
INSERT INTO event_type_heads SELECT event_type,MAX(sequence) FROM events GROUP BY event_type
/
CREATE TABLE job_event_heads(job_id VARCHAR(36) COLLATE utf8mb4_0900_bin PRIMARY KEY,job_type LONGTEXT COLLATE utf8mb4_0900_bin NOT NULL,job_type_key BINARY(32) NOT NULL,sequence BIGINT NOT NULL,FOREIGN KEY(job_id) REFERENCES jobs(id),FOREIGN KEY(sequence) REFERENCES events(sequence))
/
CREATE INDEX job_event_heads_type ON job_event_heads(job_type_key,sequence DESC)
/
INSERT INTO job_event_heads SELECT j.id,j.job_type,j.job_type_key,q.sequence FROM jobs j JOIN (
SELECT JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.job_id')) COLLATE utf8mb4_0900_bin AS job_id,MAX(sequence) AS sequence FROM events
WHERE source='kernel.runtime' AND event_type IN ('kernel.job.created','kernel.job.state_changed') AND JSON_TYPE(JSON_EXTRACT(payload_json,'$.job_id')) COLLATE utf8mb4_0900_bin='STRING'
GROUP BY JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.job_id')) COLLATE utf8mb4_0900_bin) q ON q.job_id=j.id COLLATE utf8mb4_0900_bin
/
CREATE TRIGGER corpus_event_insert AFTER INSERT ON events FOR EACH ROW BEGIN
    INSERT INTO event_type_heads VALUES(NEW.event_type,NEW.sequence) ON DUPLICATE KEY UPDATE sequence=GREATEST(sequence,NEW.sequence);
    IF NEW.source='kernel.runtime' AND NEW.event_type IN ('kernel.job.created','kernel.job.state_changed') AND JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.job_id')) COLLATE utf8mb4_0900_bin='STRING' THEN
        INSERT INTO job_event_heads SELECT id,job_type,job_type_key,NEW.sequence FROM jobs WHERE id=JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.job_id')) COLLATE utf8mb4_0900_bin
        ON DUPLICATE KEY UPDATE sequence=GREATEST(sequence,NEW.sequence);
    END IF;
END
/
CREATE TRIGGER corpus_job_insert AFTER INSERT ON jobs FOR EACH ROW BEGIN
    INSERT INTO job_event_heads SELECT NEW.id,NEW.job_type,NEW.job_type_key,MAX(sequence) FROM events
    WHERE correlation_job_id=UNHEX(SHA2(NEW.id,256)) AND JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.job_id')) COLLATE utf8mb4_0900_bin=NEW.id AND JSON_TYPE(JSON_EXTRACT(payload_json,'$.job_id')) COLLATE utf8mb4_0900_bin='STRING'
      AND source='kernel.runtime' AND event_type IN ('kernel.job.created','kernel.job.state_changed') HAVING MAX(sequence) IS NOT NULL;
END
/
CREATE TRIGGER corpus_job_update AFTER UPDATE ON jobs FOR EACH ROW BEGIN
    UPDATE job_event_heads SET job_type=NEW.job_type,job_type_key=NEW.job_type_key WHERE job_id=NEW.id;
END
/
CREATE TRIGGER corpus_job_delete BEFORE DELETE ON jobs FOR EACH ROW BEGIN DELETE FROM job_event_heads WHERE job_id=OLD.id; END
/
CREATE TRIGGER mysql_changed_dc4746efd260c6a3 BEFORE INSERT ON event_type_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_23f0bdfd9c3a45a6 BEFORE UPDATE ON event_type_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_4ac8d6ac6f81990f BEFORE DELETE ON event_type_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_b355468c49015d96 BEFORE INSERT ON job_event_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_93d1d3cb0b4029b1 BEFORE UPDATE ON job_event_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_18a95cc0d02aa5c6 BEFORE DELETE ON job_event_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
