-- Exact operation locators; full typed predicates and canonical decoding remain.
CREATE INDEX events_correlation_parent_operation_id ON events(json_extract(payload_json,'$.parent_operation_id'),event_type,sequence) WHERE json_type(payload_json,'$.parent_operation_id')='text';
CREATE INDEX events_correlation_agent_run_invocation_id ON events(json_extract(payload_json,'$.agent_run_invocation_id'),event_type,sequence) WHERE json_type(payload_json,'$.agent_run_invocation_id')='text';
CREATE INDEX events_correlation_child_model_invocation_id ON events(json_extract(payload_json,'$.child_model_invocation_id'),event_type,sequence) WHERE json_type(payload_json,'$.child_model_invocation_id')='text';
CREATE INDEX events_correlation_turn_id ON events(json_extract(payload_json,'$.turn_id'),event_type,sequence) WHERE json_type(payload_json,'$.turn_id')='text';
CREATE INDEX events_correlation_conversation_id ON events(json_extract(payload_json,'$.conversation_id'),event_type,sequence) WHERE json_type(payload_json,'$.conversation_id')='text';
CREATE INDEX events_correlation_brane_id ON events(json_extract(payload_json,'$.brane_id'),event_type,sequence) WHERE json_type(payload_json,'$.brane_id')='text';
CREATE INDEX events_correlation_relation_id ON events(json_extract(payload_json,'$.relation_id'),event_type,sequence) WHERE json_type(payload_json,'$.relation_id')='text';
CREATE INDEX events_correlation_source_id ON events(json_extract(payload_json,'$.source_id'),event_type,sequence) WHERE json_type(payload_json,'$.source_id')='text';

-- Owner recovery looks up one exact operation scope, not all active issues.
CREATE INDEX operational_scope_page ON operational_failures(active,json_extract(payload_json,'$.observation.operation'),json_extract(payload_json,'$.observation.scope_id'),json_extract(payload_json,'$.observation.plugin_id'),failure_id);

-- Include settled approvals in the exact Run inventory without scanning other Runs.
CREATE INDEX tool_approvals_run_lookup ON agent_tool_operation_approvals(run_id,approval_id);

-- Projection-only turn changes invalidate the settled worker closure prefix.
ALTER TABLE worker_wake_state ADD COLUMN turn_projection_revision INTEGER DEFAULT 0 NOT NULL;
CREATE TABLE turn_projection_changes(turn_id TEXT PRIMARY KEY,revision INTEGER NOT NULL);
CREATE INDEX turn_projection_change_revision ON turn_projection_changes(revision,turn_id);
CREATE INDEX turn_worker_state_lookup ON conversation_agent_turns(state,turn_id);
CREATE TRIGGER turn_projection_changed_i AFTER INSERT ON conversation_agent_turns BEGIN UPDATE worker_wake_state SET turn_projection_revision=turn_projection_revision+1 WHERE singleton=1 AND turn_projection_revision<9223372036854775807; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Worker change clock is unavailable') END; INSERT INTO turn_projection_changes SELECT CASE WHEN typeof(NEW.turn_id)='text' AND length(NEW.turn_id)=36 THEN NEW.turn_id ELSE '#' END,turn_projection_revision FROM worker_wake_state WHERE singleton=1 ON CONFLICT(turn_id) DO UPDATE SET revision=excluded.revision; END;
CREATE TRIGGER turn_projection_changed_u AFTER UPDATE ON conversation_agent_turns BEGIN UPDATE worker_wake_state SET turn_projection_revision=turn_projection_revision+1 WHERE singleton=1 AND turn_projection_revision<9223372036854775807; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Worker change clock is unavailable') END; INSERT INTO turn_projection_changes SELECT CASE WHEN typeof(OLD.turn_id)='text' AND length(OLD.turn_id)=36 THEN OLD.turn_id ELSE '#' END,turn_projection_revision FROM worker_wake_state WHERE singleton=1 ON CONFLICT(turn_id) DO UPDATE SET revision=excluded.revision; INSERT INTO turn_projection_changes SELECT CASE WHEN typeof(NEW.turn_id)='text' AND length(NEW.turn_id)=36 THEN NEW.turn_id ELSE '#' END,turn_projection_revision FROM worker_wake_state WHERE singleton=1 ON CONFLICT(turn_id) DO UPDATE SET revision=excluded.revision; END;
CREATE TRIGGER turn_projection_changed_d AFTER DELETE ON conversation_agent_turns BEGIN UPDATE worker_wake_state SET turn_projection_revision=turn_projection_revision+1 WHERE singleton=1 AND turn_projection_revision<9223372036854775807; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Worker change clock is unavailable') END; INSERT INTO turn_projection_changes SELECT CASE WHEN typeof(OLD.turn_id)='text' AND length(OLD.turn_id)=36 THEN OLD.turn_id ELSE '#' END,turn_projection_revision FROM worker_wake_state WHERE singleton=1 ON CONFLICT(turn_id) DO UPDATE SET revision=excluded.revision; END;
CREATE TRIGGER "sc_turn_projection_changes_i" BEFORE INSERT ON turn_projection_changes BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_turn_projection_changes_u" BEFORE UPDATE ON turn_projection_changes BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_turn_projection_changes_d" BEFORE DELETE ON turn_projection_changes BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;

CREATE INDEX events_permission_exact ON events(event_type,json_extract(payload_json,'$.caller_plugin_id'),json_extract(payload_json,'$.capability_name'),json_extract(payload_json,'$.risk_class'),sequence);

CREATE INDEX events_scoped_permission_exact ON events(event_type,json_extract(payload_json,'$.caller_plugin_id'),json_extract(payload_json,'$.capability_name'),json_extract(payload_json,'$.risk_class'),json_extract(payload_json,'$.authority_scope_schema_id'),json_extract(payload_json,'$.authority_scope_digest'),sequence);
