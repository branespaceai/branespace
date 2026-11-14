-- Disposable watermarks, derived from canonical immutable events and current
-- Job projections. Backfill is maintenance work; runtime reads are keyed.
CREATE TABLE event_type_heads (
    event_type TEXT PRIMARY KEY COLLATE BINARY,
    sequence INTEGER NOT NULL REFERENCES events(sequence)
) WITHOUT ROWID;
INSERT INTO event_type_heads SELECT event_type,MAX(sequence) FROM events GROUP BY event_type;
CREATE TABLE job_event_heads (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id),
    job_type TEXT NOT NULL COLLATE BINARY,
    sequence INTEGER NOT NULL REFERENCES events(sequence)
) WITHOUT ROWID;
CREATE INDEX job_event_heads_type ON job_event_heads(job_type,sequence DESC);
INSERT INTO job_event_heads
SELECT j.id,j.job_type,MAX(e.sequence) FROM jobs j JOIN events e
ON json_extract(e.payload_json,'$.job_id')=j.id
WHERE e.source='kernel.runtime' AND e.event_type IN ('kernel.job.created','kernel.job.state_changed')
GROUP BY j.id,j.job_type;
CREATE TRIGGER corpus_event_insert AFTER INSERT ON events BEGIN
    INSERT INTO event_type_heads VALUES (NEW.event_type,NEW.sequence)
    ON CONFLICT(event_type) DO UPDATE SET sequence=MAX(sequence,excluded.sequence);
    INSERT INTO job_event_heads
    SELECT id,job_type,NEW.sequence FROM jobs WHERE id=json_extract(NEW.payload_json,'$.job_id')
      AND NEW.source='kernel.runtime' AND NEW.event_type IN ('kernel.job.created','kernel.job.state_changed')
    ON CONFLICT(job_id) DO UPDATE SET sequence=MAX(sequence,excluded.sequence);
END;
CREATE TRIGGER corpus_job_insert AFTER INSERT ON jobs BEGIN
    INSERT INTO job_event_heads SELECT NEW.id,NEW.job_type,MAX(sequence) FROM events
    WHERE json_extract(payload_json,'$.job_id')=NEW.id AND source='kernel.runtime'
      AND event_type IN ('kernel.job.created','kernel.job.state_changed') HAVING MAX(sequence) IS NOT NULL;
END;
CREATE TRIGGER corpus_job_update AFTER UPDATE OF job_type ON jobs BEGIN
    UPDATE job_event_heads SET job_type=NEW.job_type WHERE job_id=NEW.id;
END;
CREATE TRIGGER corpus_job_delete BEFORE DELETE ON jobs BEGIN
    DELETE FROM job_event_heads WHERE job_id=OLD.id;
END;
CREATE TRIGGER "sc_event_type_heads_i" BEFORE INSERT ON "event_type_heads" BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_event_type_heads_u" BEFORE UPDATE ON "event_type_heads" BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_event_type_heads_d" BEFORE DELETE ON "event_type_heads" BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_job_event_heads_i" BEFORE INSERT ON "job_event_heads" BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_job_event_heads_u" BEFORE UPDATE ON "job_event_heads" BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_job_event_heads_d" BEFORE DELETE ON "job_event_heads" BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
