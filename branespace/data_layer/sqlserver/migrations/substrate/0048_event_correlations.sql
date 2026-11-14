-- Exact operation locators; full typed predicates and canonical decoding remain.
ALTER TABLE events ADD correlation_move_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'move_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_move_id ON events(correlation_move_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_invocation_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'invocation_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_invocation_id ON events(correlation_invocation_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_run_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'run_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_run_id ON events(correlation_run_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_operation_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'operation_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_operation_id ON events(correlation_operation_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_parent_operation_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'parent_operation_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_parent_operation_id ON events(correlation_parent_operation_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_capability_name AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'capability_name',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_capability_name ON events(correlation_capability_name,event_type,sequence)
/
ALTER TABLE events ADD correlation_agent_run_invocation_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'agent_run_invocation_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_agent_run_invocation_id ON events(correlation_agent_run_invocation_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_child_model_invocation_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'child_model_invocation_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_child_model_invocation_id ON events(correlation_child_model_invocation_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_turn_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_turn_id ON events(correlation_turn_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_conversation_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'conversation_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_conversation_id ON events(correlation_conversation_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_brane_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'brane_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_brane_id ON events(correlation_brane_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_relation_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'relation_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_relation_id ON events(correlation_relation_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_source_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'source_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_source_id ON events(correlation_source_id,event_type,sequence)
/

-- Status history is keyed to one failure, including repeated facts.
ALTER TABLE events ADD correlation_failure_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'failure_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_failure_id ON events(correlation_failure_id,event_type,sequence)
/

-- Owner recovery looks up one exact operation scope, not all active issues.
ALTER TABLE operational_failures ADD scope_operation AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$.observation',N'operation',N'1'))))) PERSISTED
/
ALTER TABLE operational_failures ADD scope_scope_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$.observation',N'scope_id',N'1'))))) PERSISTED
/
ALTER TABLE operational_failures ADD scope_plugin_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$.observation',N'plugin_id',N'1'))))) PERSISTED
/
CREATE INDEX operational_scope_page ON operational_failures(active,scope_operation,scope_scope_id,scope_plugin_id,failure_id)
/

-- Include settled approvals in the exact Run inventory without scanning other Runs.
CREATE INDEX tool_approvals_run_lookup ON agent_tool_operation_approvals(run_id,approval_id)
/

-- Projection-only turn changes invalidate the settled worker closure prefix.
ALTER TABLE worker_wake_state ADD turn_projection_revision bigint DEFAULT 0 NOT NULL
/
CREATE TABLE turn_projection_changes(turn_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY,revision bigint NOT NULL)
/
CREATE INDEX turn_projection_change_revision ON turn_projection_changes(revision,turn_id)
/
CREATE INDEX turn_worker_state_lookup ON conversation_agent_turns(state,turn_id)
/
CREATE OR ALTER TRIGGER turn_projection_changed ON conversation_agent_turns AFTER INSERT,UPDATE,DELETE AS
BEGIN
 SET XACT_ABORT ON; SET NOCOUNT ON;
 IF NOT EXISTS(SELECT 1 FROM inserted) AND NOT EXISTS(SELECT 1 FROM deleted) RETURN;
 UPDATE worker_wake_state SET turn_projection_revision=turn_projection_revision+1 WHERE singleton=1 AND turn_projection_revision<9223372036854775807;
 IF @@ROWCOUNT<>1 THROW 50023,'Worker change clock is unavailable',1;
 DECLARE @revision bigint=(SELECT turn_projection_revision FROM worker_wake_state WHERE singleton=1);
 MERGE turn_projection_changes AS target USING (
  SELECT CASE WHEN DATALENGTH(turn_id)=72 THEN turn_id ELSE N'#' END AS turn_id FROM inserted
  UNION SELECT CASE WHEN DATALENGTH(turn_id)=72 THEN turn_id ELSE N'#' END FROM deleted
 ) AS selected ON target.turn_id=selected.turn_id
 WHEN MATCHED THEN UPDATE SET revision=@revision
 WHEN NOT MATCHED THEN INSERT(turn_id,revision) VALUES(selected.turn_id,@revision);
END
/
CREATE OR ALTER TRIGGER core_changed_3db8c5521319cad8 ON turn_projection_changes AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/

ALTER TABLE events ADD permission_coordinate AS (CASE WHEN event_type IN ('kernel.permission.granted','kernel.permission.revoked') AND ([__core__].core_json_scalar(payload_json,N'$',N'caller_plugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NOT NULL AND ([__core__].core_json_scalar(payload_json,N'$',N'capability_name',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NOT NULL AND ([__core__].core_json_scalar(payload_json,N'$',N'risk_class',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NOT NULL THEN [__core__].core_scoped_grant_coordinate(([__core__].core_json_scalar(payload_json,N'$',N'caller_plugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8),([__core__].core_json_scalar(payload_json,N'$',N'capability_name',N'1') COLLATE Latin1_General_100_BIN2_UTF8),([__core__].core_json_scalar(payload_json,N'$',N'risk_class',N'1') COLLATE Latin1_General_100_BIN2_UTF8),N'permission-key-v1',N'permission-key-v1') END) PERSISTED
/
CREATE INDEX events_permission_exact ON events(permission_coordinate,event_type,sequence)
/

ALTER TABLE events ADD scoped_permission_coordinate AS (CASE WHEN event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND ([__core__].core_json_scalar(payload_json,N'$',N'caller_plugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NOT NULL AND ([__core__].core_json_scalar(payload_json,N'$',N'capability_name',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NOT NULL AND ([__core__].core_json_scalar(payload_json,N'$',N'risk_class',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NOT NULL AND ([__core__].core_json_scalar(payload_json,N'$',N'authority_scope_schema_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NOT NULL AND ([__core__].core_json_scalar(payload_json,N'$',N'authority_scope_digest',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NOT NULL THEN [__core__].core_scoped_grant_coordinate(([__core__].core_json_scalar(payload_json,N'$',N'caller_plugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8),([__core__].core_json_scalar(payload_json,N'$',N'capability_name',N'1') COLLATE Latin1_General_100_BIN2_UTF8),([__core__].core_json_scalar(payload_json,N'$',N'risk_class',N'1') COLLATE Latin1_General_100_BIN2_UTF8),([__core__].core_json_scalar(payload_json,N'$',N'authority_scope_schema_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8),([__core__].core_json_scalar(payload_json,N'$',N'authority_scope_digest',N'1') COLLATE Latin1_General_100_BIN2_UTF8)) END) PERSISTED
/
CREATE INDEX events_scoped_permission_exact ON events(scoped_permission_coordinate,event_type,sequence)
/
