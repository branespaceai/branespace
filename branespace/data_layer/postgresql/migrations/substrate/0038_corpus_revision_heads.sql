-- Rebuildable content-free watermarks; canonical events remain truth.

CREATE INDEX events_corpus_job ON events((payload_json::json->>'job_id'),sequence);
CREATE TABLE event_type_heads(event_type TEXT COLLATE "C" PRIMARY KEY,sequence BIGINT NOT NULL REFERENCES events(sequence));
INSERT INTO event_type_heads SELECT event_type,MAX(sequence) FROM events GROUP BY event_type;
CREATE TABLE job_event_heads(job_id TEXT PRIMARY KEY REFERENCES jobs(id),job_type TEXT COLLATE "C" NOT NULL,sequence BIGINT NOT NULL REFERENCES events(sequence));
CREATE INDEX job_event_heads_type ON job_event_heads(job_type,sequence DESC);
INSERT INTO job_event_heads SELECT j.id,j.job_type,MAX(e.sequence) FROM jobs j JOIN events e ON j.id=e.payload_json::json->>'job_id'
WHERE e.source='kernel.runtime' AND e.event_type IN ('kernel.job.created','kernel.job.state_changed') GROUP BY j.id,j.job_type;
CREATE FUNCTION maintain_corpus_event_head() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    EXECUTE format('INSERT INTO %I.event_type_heads VALUES ($1,$2) ON CONFLICT(event_type) DO UPDATE SET sequence=GREATEST(event_type_heads.sequence,excluded.sequence)',TG_TABLE_SCHEMA) USING NEW.event_type,NEW.sequence;
    IF NEW.source='kernel.runtime' AND NEW.event_type IN ('kernel.job.created','kernel.job.state_changed') THEN
        EXECUTE format('INSERT INTO %I.job_event_heads SELECT id,job_type,$1 FROM %I.jobs WHERE id=$2 ON CONFLICT(job_id) DO UPDATE SET sequence=GREATEST(job_event_heads.sequence,excluded.sequence)',TG_TABLE_SCHEMA,TG_TABLE_SCHEMA) USING NEW.sequence,NEW.payload_json::json->>'job_id';
    END IF;
    RETURN NEW;
END; $$;
REVOKE ALL ON FUNCTION maintain_corpus_event_head() FROM PUBLIC;
CREATE TRIGGER corpus_event_insert AFTER INSERT ON events FOR EACH ROW EXECUTE FUNCTION maintain_corpus_event_head();
CREATE FUNCTION maintain_corpus_job_head() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        EXECUTE format('DELETE FROM %I.job_event_heads WHERE job_id=$1',TG_TABLE_SCHEMA) USING OLD.id;
        RETURN OLD;
    ELSIF TG_OP='UPDATE' THEN
        EXECUTE format('UPDATE %I.job_event_heads SET job_type=$1 WHERE job_id=$2',TG_TABLE_SCHEMA) USING NEW.job_type,NEW.id;
    ELSE
        EXECUTE format('INSERT INTO %I.job_event_heads SELECT $1,$2,MAX(sequence) FROM %I.events WHERE payload_json::json->>''job_id''=$1 AND source=''kernel.runtime'' AND event_type IN (''kernel.job.created'',''kernel.job.state_changed'') HAVING MAX(sequence) IS NOT NULL',TG_TABLE_SCHEMA,TG_TABLE_SCHEMA) USING NEW.id,NEW.job_type;
    END IF;
    RETURN NEW;
END; $$;
REVOKE ALL ON FUNCTION maintain_corpus_job_head() FROM PUBLIC;
CREATE TRIGGER corpus_job_insert AFTER INSERT OR UPDATE ON jobs FOR EACH ROW EXECUTE FUNCTION maintain_corpus_job_head();
CREATE TRIGGER corpus_job_delete BEFORE DELETE ON jobs FOR EACH ROW EXECUTE FUNCTION maintain_corpus_job_head();
CREATE TRIGGER core_storage_changed BEFORE INSERT OR UPDATE OR DELETE ON event_type_heads FOR EACH STATEMENT EXECUTE FUNCTION maintain_storage_change_revision();
CREATE TRIGGER core_storage_changed BEFORE INSERT OR UPDATE OR DELETE ON job_event_heads FOR EACH STATEMENT EXECUTE FUNCTION maintain_storage_change_revision();
