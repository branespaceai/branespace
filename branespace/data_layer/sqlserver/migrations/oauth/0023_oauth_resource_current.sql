-- Bounded OAuth resource custody coordinates; canonical events remain authoritative.
-- Only explicit maintenance completes the initial projection; runtime advances its exact head.
ALTER TABLE events ADD oauth_use_kind AS (CONVERT(nvarchar(10),CASE WHEN event_type IN ('kernel.agent_tool.catalog.reserved','kernel.agent_tool.catalog.dispatch_started','kernel.agent_tool.catalog.observed','kernel.agent_tool.catalog.rejected') THEN 'catalog' WHEN (event_type IN ('kernel.agent_tool.invocation.reserved','kernel.agent_tool.invocation.dispatch_started','kernel.agent_tool.invocation.settled','kernel.agent_tool.invocation.custody_closed') OR (event_type='kernel.agent_tool.recipient_acceptance.invalidated' AND (JSON_PATH_EXISTS(payload_json, '$.invocation_id')=1 OR JSON_PATH_EXISTS(payload_json, '$.authorization_binding_digest')=1 OR JSON_PATH_EXISTS(payload_json, '$.receipt_record')=1 OR JSON_PATH_EXISTS(payload_json, '$.receipt_digest')=1))) THEN 'tool' WHEN event_type='kernel.capability.invocation.traced' AND JSON_PATH_EXISTS(payload_json, '$.protected_resource_invocation')=1 THEN 'capability' END) COLLATE Latin1_General_100_BIN2_UTF8) PERSISTED
/
ALTER TABLE events ADD oauth_use_identity AS (CONVERT(nvarchar(36),CASE WHEN event_type IN ('kernel.agent_tool.catalog.reserved','kernel.agent_tool.catalog.dispatch_started','kernel.agent_tool.catalog.observed','kernel.agent_tool.catalog.rejected') THEN (CASE WHEN DATALENGTH(JSON_VALUE(payload_json, '$.operation_id'))<=72 THEN CONVERT(nvarchar(36),JSON_VALUE(payload_json, '$.operation_id')) END) WHEN (event_type IN ('kernel.agent_tool.invocation.reserved','kernel.agent_tool.invocation.dispatch_started','kernel.agent_tool.invocation.settled','kernel.agent_tool.invocation.custody_closed') OR (event_type='kernel.agent_tool.recipient_acceptance.invalidated' AND (JSON_PATH_EXISTS(payload_json, '$.invocation_id')=1 OR JSON_PATH_EXISTS(payload_json, '$.authorization_binding_digest')=1 OR JSON_PATH_EXISTS(payload_json, '$.receipt_record')=1 OR JSON_PATH_EXISTS(payload_json, '$.receipt_digest')=1))) OR (event_type='kernel.capability.invocation.traced' AND JSON_PATH_EXISTS(payload_json, '$.protected_resource_invocation')=1) THEN (CASE WHEN DATALENGTH(JSON_VALUE(payload_json, '$.invocation_id'))<=72 THEN CONVERT(nvarchar(36),JSON_VALUE(payload_json, '$.invocation_id')) END) END) COLLATE Latin1_General_100_BIN2_UTF8) PERSISTED
/
ALTER TABLE events ADD oauth_use_binding AS (CONVERT(nvarchar(71),CASE WHEN event_type='kernel.agent_tool.catalog.reserved' THEN (CASE WHEN DATALENGTH(JSON_VALUE(payload_json, '$.record.authority_scope.authorization_binding_digest'))<=142 THEN CONVERT(nvarchar(71),JSON_VALUE(payload_json, '$.record.authority_scope.authorization_binding_digest')) END) WHEN event_type='kernel.agent_tool.invocation.reserved' THEN (CASE WHEN DATALENGTH(JSON_VALUE(payload_json, '$.record.approved_record.authorization_binding_digest'))<=142 THEN CONVERT(nvarchar(71),JSON_VALUE(payload_json, '$.record.approved_record.authorization_binding_digest')) END) WHEN event_type='kernel.capability.invocation.traced' AND JSON_PATH_EXISTS(payload_json, '$.protected_resource_invocation')=1 AND (CASE WHEN DATALENGTH(JSON_VALUE(payload_json, '$.invocation_state'))<=64 THEN CONVERT(nvarchar(32),JSON_VALUE(payload_json, '$.invocation_state')) END)='reserved' THEN (CASE WHEN DATALENGTH(JSON_VALUE(payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest'))<=142 THEN CONVERT(nvarchar(71),JSON_VALUE(payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest')) END) END) COLLATE Latin1_General_100_BIN2_UTF8) PERSISTED
/
ALTER TABLE events ADD oauth_use_present AS (CONVERT(bigint,CASE WHEN (CASE WHEN event_type IN ('kernel.agent_tool.catalog.reserved','kernel.agent_tool.catalog.dispatch_started','kernel.agent_tool.catalog.observed','kernel.agent_tool.catalog.rejected') THEN 'catalog' WHEN (event_type IN ('kernel.agent_tool.invocation.reserved','kernel.agent_tool.invocation.dispatch_started','kernel.agent_tool.invocation.settled','kernel.agent_tool.invocation.custody_closed') OR (event_type='kernel.agent_tool.recipient_acceptance.invalidated' AND (JSON_PATH_EXISTS(payload_json, '$.invocation_id')=1 OR JSON_PATH_EXISTS(payload_json, '$.authorization_binding_digest')=1 OR JSON_PATH_EXISTS(payload_json, '$.receipt_record')=1 OR JSON_PATH_EXISTS(payload_json, '$.receipt_digest')=1))) THEN 'tool' WHEN event_type='kernel.capability.invocation.traced' AND JSON_PATH_EXISTS(payload_json, '$.protected_resource_invocation')=1 THEN 'capability' END) IS NOT NULL THEN 1 ELSE 0 END)) PERSISTED
/
CREATE INDEX oauth_use_identity_idx ON events (oauth_use_kind,oauth_use_identity,sequence)
/
CREATE INDEX oauth_use_binding_idx ON events (oauth_use_binding,sequence)
/
CREATE INDEX oauth_use_tail_idx ON events (oauth_use_present,sequence)
/
CREATE TABLE oauth_resource_use_current (
    resource_kind nvarchar(10) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(resource_kind)<=20),
    resource_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(resource_id)<=72),
    binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(binding_digest)<=142),
    reservation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(reservation_event_id)<=72),
    dispatch_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(dispatch_event_id)<=72),
    terminal_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(terminal_event_id)<=72),
    closure_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(closure_event_id)<=72),
    rejection_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(rejection_event_id)<=72),
    last_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(last_event_id)<=72),
    last_sequence BIGINT NOT NULL CHECK (last_sequence BETWEEN 1 AND 9223372036854775807),
    held_refresh BIGINT NOT NULL CHECK (held_refresh BETWEEN 0 AND 1),
    held_replacement BIGINT NOT NULL CHECK (held_replacement BETWEEN 0 AND 1),
    PRIMARY KEY NONCLUSTERED (resource_kind,resource_id),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (dispatch_event_id) REFERENCES events(id),
    FOREIGN KEY (terminal_event_id) REFERENCES events(id),
    FOREIGN KEY (closure_event_id) REFERENCES events(id),
    FOREIGN KEY (rejection_event_id) REFERENCES events(id),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK (resource_kind IN ('catalog','tool','capability')),
    CHECK (held_replacement<=held_refresh),
    CHECK (held_refresh=0 OR dispatch_event_id IS NOT NULL)
)
/
CREATE INDEX oauth_use_refresh_idx ON oauth_resource_use_current (binding_digest,held_refresh,resource_kind,resource_id)
/
CREATE INDEX oauth_use_replacement_idx ON oauth_resource_use_current (binding_digest,held_replacement,resource_kind,resource_id)
/
CREATE TABLE oauth_resource_use_bindings (
    binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(binding_digest)<=142),
    first_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(first_event_id)<=72),
    last_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(last_event_id)<=72),
    last_sequence BIGINT NOT NULL CHECK (last_sequence BETWEEN 1 AND 9223372036854775807),
    last_resource_kind nvarchar(10) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(last_resource_kind)<=20),
    last_resource_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(last_resource_id)<=72),
    held_refresh_count BIGINT NOT NULL CHECK (held_refresh_count BETWEEN 0 AND 9223372036854775807),
    held_replacement_count BIGINT NOT NULL CHECK (held_replacement_count BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY NONCLUSTERED (binding_digest),
    FOREIGN KEY (first_event_id) REFERENCES events(id),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK (last_resource_kind IN ('catalog','tool','capability')),
    CHECK (held_replacement_count<=held_refresh_count)
)
/
CREATE TABLE oauth_resource_use_projection_state (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    format_version BIGINT NOT NULL CHECK (format_version BETWEEN 1 AND 1),
    complete BIGINT NOT NULL CHECK (complete BETWEEN 0 AND 1),
    PRIMARY KEY NONCLUSTERED (singleton)
)
/
INSERT INTO oauth_resource_use_projection_state (singleton,format_version,complete) VALUES (1,1,0)
/
CREATE TABLE oauth_resource_use_global (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    last_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(last_event_id)<=72),
    last_sequence BIGINT NOT NULL CHECK (last_sequence BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY NONCLUSTERED (singleton),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK ((last_event_id IS NULL AND last_sequence=0) OR (last_event_id IS NOT NULL AND last_sequence>0))
)
/
INSERT INTO oauth_resource_use_global (singleton,last_event_id,last_sequence) VALUES (1,NULL,0)
/
CREATE TRIGGER core_changed_1269cf168ae8c346 ON oauth_resource_use_bindings AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_03f1fde3f1a7cd2f ON oauth_resource_use_current AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_b729c8015c388176 ON oauth_resource_use_global AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_9d8541261ae09df6 ON oauth_resource_use_projection_state AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
