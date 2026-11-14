-- Exact operation locators; full typed predicates and canonical decoding remain.
CREATE INDEX events_correlation_move_id ON events(((payload_json::jsonb->>'move_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'move_id')='string';
CREATE INDEX events_correlation_invocation_id ON events(((payload_json::jsonb->>'invocation_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'invocation_id')='string';
CREATE INDEX events_correlation_job_id ON events(((payload_json::jsonb->>'job_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'job_id')='string';
CREATE INDEX events_correlation_run_id ON events(((payload_json::jsonb->>'run_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'run_id')='string';
CREATE INDEX events_correlation_operation_id ON events(((payload_json::jsonb->>'operation_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'operation_id')='string';
CREATE INDEX events_correlation_parent_operation_id ON events(((payload_json::jsonb->>'parent_operation_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'parent_operation_id')='string';
CREATE INDEX events_correlation_capability_name ON events(((payload_json::jsonb->>'capability_name') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'capability_name')='string';
CREATE INDEX events_correlation_agent_run_invocation_id ON events(((payload_json::jsonb->>'agent_run_invocation_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'agent_run_invocation_id')='string';
CREATE INDEX events_correlation_child_model_invocation_id ON events(((payload_json::jsonb->>'child_model_invocation_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'child_model_invocation_id')='string';
CREATE INDEX events_correlation_turn_id ON events(((payload_json::jsonb->>'turn_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'turn_id')='string';
CREATE INDEX events_correlation_conversation_id ON events(((payload_json::jsonb->>'conversation_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'conversation_id')='string';
CREATE INDEX events_correlation_brane_id ON events(((payload_json::jsonb->>'brane_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'brane_id')='string';
CREATE INDEX events_correlation_relation_id ON events(((payload_json::jsonb->>'relation_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'relation_id')='string';
CREATE INDEX events_correlation_source_id ON events(((payload_json::jsonb->>'source_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'source_id')='string';

-- Owner recovery looks up one exact operation scope, not all active issues.
CREATE INDEX operational_scope_page ON operational_failures(active,((payload_json::jsonb->'observation'->>'operation') COLLATE "C"),((payload_json::jsonb->'observation'->>'scope_id') COLLATE "C"),((payload_json::jsonb->'observation'->>'plugin_id') COLLATE "C"),failure_id);

-- Include settled approvals in the exact Run inventory without scanning other Runs.
CREATE INDEX tool_approvals_run_lookup ON agent_tool_operation_approvals(run_id,approval_id);

-- Projection-only turn changes invalidate the settled worker closure prefix.
ALTER TABLE worker_wake_state ADD COLUMN turn_projection_revision BIGINT DEFAULT 0 NOT NULL;
CREATE TABLE turn_projection_changes(turn_id TEXT COLLATE "C" PRIMARY KEY,revision BIGINT NOT NULL);
CREATE INDEX turn_projection_change_revision ON turn_projection_changes(revision,turn_id);
CREATE INDEX turn_worker_state_lookup ON conversation_agent_turns(state,turn_id);
CREATE FUNCTION maintain_turn_projection_change() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE revision_value bigint;
BEGIN
 EXECUTE format('UPDATE %I.worker_wake_state SET turn_projection_revision=turn_projection_revision+1 WHERE singleton=1 AND turn_projection_revision<9223372036854775807 RETURNING turn_projection_revision',TG_TABLE_SCHEMA) INTO revision_value;
 IF revision_value IS NULL THEN RAISE EXCEPTION 'Worker change clock is unavailable'; END IF;
 IF TG_OP<>'INSERT' THEN EXECUTE format('INSERT INTO %I.turn_projection_changes VALUES($1,$2) ON CONFLICT(turn_id) DO UPDATE SET revision=excluded.revision',TG_TABLE_SCHEMA) USING CASE WHEN length(OLD.turn_id)=36 THEN OLD.turn_id ELSE '#' END,revision_value; END IF;
 IF TG_OP<>'DELETE' THEN EXECUTE format('INSERT INTO %I.turn_projection_changes VALUES($1,$2) ON CONFLICT(turn_id) DO UPDATE SET revision=excluded.revision',TG_TABLE_SCHEMA) USING CASE WHEN length(NEW.turn_id)=36 THEN NEW.turn_id ELSE '#' END,revision_value; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION maintain_turn_projection_change() FROM PUBLIC;
CREATE TRIGGER turn_projection_changed AFTER INSERT OR UPDATE OR DELETE ON conversation_agent_turns FOR EACH ROW EXECUTE FUNCTION maintain_turn_projection_change();
CREATE TRIGGER core_storage_changed BEFORE INSERT OR UPDATE OR DELETE ON turn_projection_changes FOR EACH STATEMENT EXECUTE FUNCTION maintain_storage_change_revision();

CREATE INDEX events_permission_exact ON events(event_type,((payload_json::jsonb->>'caller_plugin_id') COLLATE "C"),((payload_json::jsonb->>'capability_name') COLLATE "C"),((payload_json::jsonb->>'risk_class') COLLATE "C"),sequence);

CREATE INDEX events_scoped_permission_exact ON events(event_type,((payload_json::jsonb->>'caller_plugin_id') COLLATE "C"),((payload_json::jsonb->>'capability_name') COLLATE "C"),((payload_json::jsonb->>'risk_class') COLLATE "C"),((payload_json::jsonb->>'authority_scope_schema_id') COLLATE "C"),((payload_json::jsonb->>'authority_scope_digest') COLLATE "C"),sequence);
