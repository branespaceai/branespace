-- Protected per-input changes for the settled queue inventory prefix.
ALTER TABLE worker_wake_state ADD COLUMN input_projection_revision BIGINT DEFAULT 0 NOT NULL;
CREATE TABLE input_projection_changes(input_id TEXT COLLATE "C" PRIMARY KEY,revision BIGINT NOT NULL);
CREATE INDEX input_projection_change_revision ON input_projection_changes(revision,input_id);
CREATE INDEX input_worker_state_lookup ON conversation_pending_inputs(state,input_id);
CREATE FUNCTION maintain_input_projection_change() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE revision_value bigint;
BEGIN
 EXECUTE format('UPDATE %I.worker_wake_state SET input_projection_revision=input_projection_revision+1 WHERE singleton=1 AND input_projection_revision<9223372036854775807 RETURNING input_projection_revision',TG_TABLE_SCHEMA) INTO revision_value;
 IF revision_value IS NULL THEN RAISE EXCEPTION 'Worker change clock is unavailable'; END IF;
 IF TG_OP<>'INSERT' THEN EXECUTE format('INSERT INTO %I.input_projection_changes VALUES($1,$2) ON CONFLICT(input_id) DO UPDATE SET revision=excluded.revision',TG_TABLE_SCHEMA) USING CASE WHEN length(OLD.input_id)=36 THEN OLD.input_id ELSE '#' END,revision_value; END IF;
 IF TG_OP<>'DELETE' THEN EXECUTE format('INSERT INTO %I.input_projection_changes VALUES($1,$2) ON CONFLICT(input_id) DO UPDATE SET revision=excluded.revision',TG_TABLE_SCHEMA) USING CASE WHEN length(NEW.input_id)=36 THEN NEW.input_id ELSE '#' END,revision_value; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION maintain_input_projection_change() FROM PUBLIC;
CREATE TRIGGER input_projection_changed AFTER INSERT OR UPDATE OR DELETE ON conversation_pending_inputs FOR EACH ROW EXECUTE FUNCTION maintain_input_projection_change();
CREATE TRIGGER core_storage_changed BEFORE INSERT OR UPDATE OR DELETE ON input_projection_changes FOR EACH STATEMENT EXECUTE FUNCTION maintain_storage_change_revision();
