-- Canonical single-Move relation candidates, including orphan event facts.
CREATE TABLE agent_relation_targets(target_id TEXT COLLATE "C" NOT NULL,event_sequence BIGINT NOT NULL REFERENCES events(sequence),PRIMARY KEY(target_id,event_sequence));
INSERT INTO agent_relation_targets SELECT DISTINCT i.value #>> '{}',e.sequence FROM events e,
LATERAL json_each(e.payload_json::json) root,
LATERAL json_array_elements(CASE WHEN json_typeof(root.value)='array' THEN root.value ELSE '[]'::json END) p,
LATERAL json_each(CASE WHEN json_typeof(p)='object' THEN p ELSE '{}'::json END) i
WHERE e.event_type='kernel.relation.created' AND EXISTS (SELECT 1 FROM json_each(e.payload_json::json) k WHERE k.key='relation_type' AND k.value #>> '{}'='core.move.attempted_model_inference')
AND root.key='participants' AND i.key='target_id' AND json_typeof(i.value)='string' AND octet_length(i.value #>> '{}')<=512;
CREATE FUNCTION maintain_agent_relation_targets() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF NEW.event_type='kernel.relation.created' THEN
  EXECUTE format('INSERT INTO %I.agent_relation_targets SELECT DISTINCT i.value #>> ''{}'',$2 FROM
LATERAL json_each($1::json) root,
LATERAL json_array_elements(CASE WHEN json_typeof(root.value)=''array'' THEN root.value ELSE ''[]''::json END) p,
LATERAL json_each(CASE WHEN json_typeof(p)=''object'' THEN p ELSE ''{}''::json END) i
WHERE TRUE AND EXISTS (SELECT 1 FROM json_each($1::json) k WHERE k.key=''relation_type'' AND k.value #>> ''{}''=''core.move.attempted_model_inference'')
AND root.key=''participants'' AND i.key=''target_id'' AND json_typeof(i.value)=''string'' AND octet_length(i.value #>> ''{}'')<=512 ON CONFLICT DO NOTHING',TG_TABLE_SCHEMA) USING NEW.payload_json,NEW.sequence;
 END IF;
 RETURN NEW;
END; $$;
REVOKE ALL ON FUNCTION maintain_agent_relation_targets() FROM PUBLIC;
CREATE TRIGGER agent_relation_target_insert AFTER INSERT ON events FOR EACH ROW EXECUTE FUNCTION maintain_agent_relation_targets();
CREATE TRIGGER core_storage_changed BEFORE INSERT OR UPDATE OR DELETE ON agent_relation_targets FOR EACH STATEMENT EXECUTE FUNCTION maintain_storage_change_revision();

-- Duplicate-preserving candidates for Job invocation uniqueness.
CREATE TABLE agent_job_invocations(invocation_id TEXT COLLATE "C" NOT NULL,job_id TEXT COLLATE "C" NOT NULL REFERENCES jobs(id),PRIMARY KEY(invocation_id,job_id));
CREATE INDEX agent_job_invocations_job ON agent_job_invocations(job_id);
INSERT INTO agent_job_invocations SELECT DISTINCT k.value #>> '{}',j.id FROM jobs j,LATERAL json_each(j.payload_json::json) k WHERE k.key='agent_run_invocation_id' AND json_typeof(k.value)='string' AND octet_length(k.value #>> '{}')<=512;
CREATE FUNCTION maintain_agent_job_invocations() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP<>'INSERT' THEN EXECUTE format('DELETE FROM %I.agent_job_invocations WHERE job_id=$1',TG_TABLE_SCHEMA) USING OLD.id; END IF;
 IF TG_OP<>'DELETE' THEN EXECUTE format('INSERT INTO %I.agent_job_invocations SELECT DISTINCT k.value #>> ''{}'',$2 FROM json_each($1::json) k WHERE k.key=''agent_run_invocation_id'' AND json_typeof(k.value)=''string'' AND octet_length(k.value #>> ''{}'')<=512',TG_TABLE_SCHEMA) USING NEW.payload_json,NEW.id; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END; $$;
REVOKE ALL ON FUNCTION maintain_agent_job_invocations() FROM PUBLIC;
CREATE TRIGGER agent_job_invocation_insert AFTER INSERT OR UPDATE OF payload_json ON jobs FOR EACH ROW EXECUTE FUNCTION maintain_agent_job_invocations();
CREATE TRIGGER agent_job_invocation_delete BEFORE DELETE ON jobs FOR EACH ROW EXECUTE FUNCTION maintain_agent_job_invocations();
CREATE TRIGGER core_storage_changed BEFORE INSERT OR UPDATE OR DELETE ON agent_job_invocations FOR EACH STATEMENT EXECUTE FUNCTION maintain_storage_change_revision();
