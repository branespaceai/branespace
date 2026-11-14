-- Exact operation locators; full typed predicates and canonical decoding remain.
CREATE INDEX events_correlation_move_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.move_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.move_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/
CREATE INDEX events_correlation_invocation_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.invocation_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.invocation_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/
CREATE INDEX events_correlation_operation_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.operation_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.operation_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/
CREATE INDEX events_correlation_parent_operation_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.parent_operation_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.parent_operation_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/
CREATE INDEX events_correlation_capability_name ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.capability_name.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.capability_name.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/
CREATE INDEX events_correlation_agent_run_invocation_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.agent_run_invocation_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.agent_run_invocation_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/
CREATE INDEX events_correlation_child_model_invocation_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.child_model_invocation_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.child_model_invocation_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/
CREATE INDEX events_correlation_turn_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.turn_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.turn_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/
CREATE INDEX events_correlation_conversation_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.conversation_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.conversation_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/
CREATE INDEX events_correlation_source_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.source_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.source_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/

-- Status history is keyed to one failure, including repeated facts.
CREATE INDEX events_correlation_failure_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.failure_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.failure_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/

-- Owner recovery looks up one exact operation scope, not all active issues.
CREATE INDEX operational_scope_page ON operational_failures(active,CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.observation.operation.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.observation.operation.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.observation.scope_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.observation.scope_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.observation.plugin_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.observation.plugin_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,failure_id)
/

-- Include settled approvals in the exact Run inventory without scanning other Runs.
CREATE INDEX tool_approvals_run_lookup ON agent_tool_operation_approvals(run_id,approval_id)
/

-- Projection-only turn changes invalidate the settled worker closure prefix.
BEGIN
 EXECUTE IMMEDIATE 'ALTER TABLE worker_wake_state ADD turn_projection_revision NUMBER(19) DEFAULT 0 NOT NULL';
 EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_00B88E5309E6 COMPILE';
END;
/
CREATE TABLE turn_projection_changes(turn_id VARCHAR2(36 BYTE) PRIMARY KEY,revision NUMBER(19) NOT NULL)
/
CREATE INDEX turn_projection_change_revision ON turn_projection_changes(revision,turn_id)
/
CREATE INDEX turn_worker_state_lookup ON conversation_agent_turns(state,turn_id)
/
CREATE OR REPLACE TRIGGER turn_projection_changed AFTER INSERT OR UPDATE OR DELETE ON conversation_agent_turns FOR EACH ROW
DECLARE revision_value NUMBER(19);
BEGIN
 UPDATE worker_wake_state SET turn_projection_revision=turn_projection_revision+1 WHERE singleton=1 AND turn_projection_revision<9223372036854775807 RETURNING turn_projection_revision INTO revision_value;
 IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Worker change clock is unavailable'); END IF;
 IF DELETING OR UPDATING THEN
  MERGE INTO turn_projection_changes target USING (SELECT CASE WHEN LENGTH(:OLD.turn_id)=36 THEN :OLD.turn_id ELSE '#' END AS turn_id FROM dual) selected ON (target.turn_id=selected.turn_id)
  WHEN MATCHED THEN UPDATE SET revision=revision_value WHEN NOT MATCHED THEN INSERT(turn_id,revision) VALUES(selected.turn_id,revision_value);
 END IF;
 IF INSERTING OR UPDATING THEN
  MERGE INTO turn_projection_changes target USING (SELECT CASE WHEN LENGTH(:NEW.turn_id)=36 THEN :NEW.turn_id ELSE '#' END AS turn_id FROM dual) selected ON (target.turn_id=selected.turn_id)
  WHEN MATCHED THEN UPDATE SET revision=revision_value WHEN NOT MATCHED THEN INSERT(turn_id,revision) VALUES(selected.turn_id,revision_value);
 END IF;
END;
/
CREATE TRIGGER turn_projection_change_clock BEFORE INSERT OR UPDATE OR DELETE ON turn_projection_changes BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/

CREATE INDEX events_permission_exact ON events(CASE WHEN event_type IN ('kernel.permission.granted','kernel.permission.revoked') AND JSON_VALUE(payload_json, '$.caller_plugin_id.stringOnly()' RETURNING CLOB) IS NOT NULL AND JSON_VALUE(payload_json, '$.capability_name.stringOnly()' RETURNING CLOB) IS NOT NULL AND JSON_VALUE(payload_json, '$.risk_class.stringOnly()' RETURNING CLOB) IS NOT NULL THEN scoped_fact_coordinate(JSON_VALUE(payload_json, '$.caller_plugin_id.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json, '$.capability_name.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json, '$.risk_class.stringOnly()' RETURNING CLOB),TO_CLOB('permission-key-v1'),TO_CLOB('permission-key-v1')) END,event_type,sequence)
/

CREATE INDEX events_scoped_permission_exact ON events(CASE WHEN event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND JSON_VALUE(payload_json, '$.caller_plugin_id.stringOnly()' RETURNING CLOB) IS NOT NULL AND JSON_VALUE(payload_json, '$.capability_name.stringOnly()' RETURNING CLOB) IS NOT NULL AND JSON_VALUE(payload_json, '$.risk_class.stringOnly()' RETURNING CLOB) IS NOT NULL AND JSON_VALUE(payload_json, '$.authority_scope_schema_id.stringOnly()' RETURNING CLOB) IS NOT NULL AND JSON_VALUE(payload_json, '$.authority_scope_digest.stringOnly()' RETURNING CLOB) IS NOT NULL THEN scoped_fact_coordinate(JSON_VALUE(payload_json, '$.caller_plugin_id.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json, '$.capability_name.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json, '$.risk_class.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json, '$.authority_scope_schema_id.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json, '$.authority_scope_digest.stringOnly()' RETURNING CLOB)) END,event_type,sequence)
/
