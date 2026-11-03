-- Bounded OAuth resource custody coordinates; canonical events remain authoritative.
-- Only explicit maintenance completes the initial projection; runtime advances its exact head.
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_use_kind VARCHAR2(10 CHAR) GENERATED ALWAYS AS (CASE WHEN event_type IN (''kernel.agent_tool.catalog.reserved'',''kernel.agent_tool.catalog.dispatch_started'',''kernel.agent_tool.catalog.observed'',''kernel.agent_tool.catalog.rejected'') THEN ''catalog'' WHEN (event_type IN (''kernel.agent_tool.invocation.reserved'',''kernel.agent_tool.invocation.dispatch_started'',''kernel.agent_tool.invocation.settled'',''kernel.agent_tool.invocation.custody_closed'') OR (event_type=''kernel.agent_tool.recipient_acceptance.invalidated'' AND (JSON_EXISTS(payload_json, ''$.invocation_id'') OR JSON_EXISTS(payload_json, ''$.authorization_binding_digest'') OR JSON_EXISTS(payload_json, ''$.receipt_record'') OR JSON_EXISTS(payload_json, ''$.receipt_digest'')))) THEN ''tool'' WHEN event_type=''kernel.capability.invocation.traced'' AND JSON_EXISTS(payload_json, ''$.protected_resource_invocation'') THEN ''capability'' END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_use_identity VARCHAR2(36 CHAR) GENERATED ALWAYS AS (CASE WHEN event_type IN (''kernel.agent_tool.catalog.reserved'',''kernel.agent_tool.catalog.dispatch_started'',''kernel.agent_tool.catalog.observed'',''kernel.agent_tool.catalog.rejected'') THEN (JSON_VALUE(payload_json, ''$.operation_id.stringOnly()'' RETURNING VARCHAR2(36) NULL ON ERROR)) WHEN (event_type IN (''kernel.agent_tool.invocation.reserved'',''kernel.agent_tool.invocation.dispatch_started'',''kernel.agent_tool.invocation.settled'',''kernel.agent_tool.invocation.custody_closed'') OR (event_type=''kernel.agent_tool.recipient_acceptance.invalidated'' AND (JSON_EXISTS(payload_json, ''$.invocation_id'') OR JSON_EXISTS(payload_json, ''$.authorization_binding_digest'') OR JSON_EXISTS(payload_json, ''$.receipt_record'') OR JSON_EXISTS(payload_json, ''$.receipt_digest'')))) OR (event_type=''kernel.capability.invocation.traced'' AND JSON_EXISTS(payload_json, ''$.protected_resource_invocation'')) THEN (JSON_VALUE(payload_json, ''$.invocation_id.stringOnly()'' RETURNING VARCHAR2(36) NULL ON ERROR)) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_use_binding VARCHAR2(71 CHAR) GENERATED ALWAYS AS (CASE WHEN event_type=''kernel.agent_tool.catalog.reserved'' THEN (JSON_VALUE(payload_json, ''$.record.authority_scope.authorization_binding_digest.stringOnly()'' RETURNING VARCHAR2(71) NULL ON ERROR)) WHEN event_type=''kernel.agent_tool.invocation.reserved'' THEN (JSON_VALUE(payload_json, ''$.record.approved_record.authorization_binding_digest.stringOnly()'' RETURNING VARCHAR2(71) NULL ON ERROR)) WHEN event_type=''kernel.capability.invocation.traced'' AND JSON_EXISTS(payload_json, ''$.protected_resource_invocation'') AND (JSON_VALUE(payload_json, ''$.invocation_state.stringOnly()'' RETURNING VARCHAR2(32) NULL ON ERROR))=''reserved'' THEN (JSON_VALUE(payload_json, ''$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest.stringOnly()'' RETURNING VARCHAR2(71) NULL ON ERROR)) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_use_present NUMBER(1) GENERATED ALWAYS AS (CASE WHEN (CASE WHEN event_type IN (''kernel.agent_tool.catalog.reserved'',''kernel.agent_tool.catalog.dispatch_started'',''kernel.agent_tool.catalog.observed'',''kernel.agent_tool.catalog.rejected'') THEN ''catalog'' WHEN (event_type IN (''kernel.agent_tool.invocation.reserved'',''kernel.agent_tool.invocation.dispatch_started'',''kernel.agent_tool.invocation.settled'',''kernel.agent_tool.invocation.custody_closed'') OR (event_type=''kernel.agent_tool.recipient_acceptance.invalidated'' AND (JSON_EXISTS(payload_json, ''$.invocation_id'') OR JSON_EXISTS(payload_json, ''$.authorization_binding_digest'') OR JSON_EXISTS(payload_json, ''$.receipt_record'') OR JSON_EXISTS(payload_json, ''$.receipt_digest'')))) THEN ''tool'' WHEN event_type=''kernel.capability.invocation.traced'' AND JSON_EXISTS(payload_json, ''$.protected_resource_invocation'') THEN ''capability'' END) IS NOT NULL THEN 1 ELSE 0 END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
CREATE INDEX oauth_use_identity_idx ON events (oauth_use_kind,oauth_use_identity,sequence)
/
CREATE INDEX oauth_use_binding_idx ON events (oauth_use_binding,sequence)
/
CREATE INDEX oauth_use_tail_idx ON events (oauth_use_present,sequence)
/
CREATE TABLE oauth_resource_use_current (
    resource_kind VARCHAR2(10 BYTE) NOT NULL CHECK (LENGTH(resource_kind)<=10),
    resource_id VARCHAR2(36 BYTE) NOT NULL CHECK (LENGTH(resource_id)<=36),
    binding_digest VARCHAR2(71 BYTE) NOT NULL CHECK (LENGTH(binding_digest)<=71),
    reservation_event_id VARCHAR2(512 BYTE) NOT NULL CHECK (LENGTH(reservation_event_id)<=36),
    dispatch_event_id VARCHAR2(512 BYTE) CHECK (LENGTH(dispatch_event_id)<=36),
    terminal_event_id VARCHAR2(512 BYTE) CHECK (LENGTH(terminal_event_id)<=36),
    closure_event_id VARCHAR2(512 BYTE) CHECK (LENGTH(closure_event_id)<=36),
    rejection_event_id VARCHAR2(512 BYTE) CHECK (LENGTH(rejection_event_id)<=36),
    last_event_id VARCHAR2(512 BYTE) NOT NULL CHECK (LENGTH(last_event_id)<=36),
    last_sequence NUMBER(19,0) NOT NULL CHECK (last_sequence BETWEEN 1 AND 9223372036854775807),
    held_refresh NUMBER(19,0) NOT NULL CHECK (held_refresh BETWEEN 0 AND 1),
    held_replacement NUMBER(19,0) NOT NULL CHECK (held_replacement BETWEEN 0 AND 1),
    PRIMARY KEY (resource_kind,resource_id),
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
    binding_digest VARCHAR2(71 BYTE) NOT NULL CHECK (LENGTH(binding_digest)<=71),
    first_event_id VARCHAR2(512 BYTE) NOT NULL CHECK (LENGTH(first_event_id)<=36),
    last_event_id VARCHAR2(512 BYTE) NOT NULL CHECK (LENGTH(last_event_id)<=36),
    last_sequence NUMBER(19,0) NOT NULL CHECK (last_sequence BETWEEN 1 AND 9223372036854775807),
    last_resource_kind VARCHAR2(10 BYTE) NOT NULL CHECK (LENGTH(last_resource_kind)<=10),
    last_resource_id VARCHAR2(36 BYTE) NOT NULL CHECK (LENGTH(last_resource_id)<=36),
    held_refresh_count NUMBER(19,0) NOT NULL CHECK (held_refresh_count BETWEEN 0 AND 9223372036854775807),
    held_replacement_count NUMBER(19,0) NOT NULL CHECK (held_replacement_count BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY (binding_digest),
    FOREIGN KEY (first_event_id) REFERENCES events(id),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK (last_resource_kind IN ('catalog','tool','capability')),
    CHECK (held_replacement_count<=held_refresh_count)
)
/
CREATE TABLE oauth_resource_use_projection_state (
    singleton NUMBER(19,0) NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    format_version NUMBER(19,0) NOT NULL CHECK (format_version BETWEEN 1 AND 1),
    complete NUMBER(19,0) NOT NULL CHECK (complete BETWEEN 0 AND 1),
    PRIMARY KEY (singleton)
)
/
INSERT INTO oauth_resource_use_projection_state (singleton,format_version,complete) VALUES (1,1,0)
/
CREATE TABLE oauth_resource_use_global (
    singleton NUMBER(19,0) NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    last_event_id VARCHAR2(512 BYTE) CHECK (LENGTH(last_event_id)<=36),
    last_sequence NUMBER(19,0) NOT NULL CHECK (last_sequence BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY (singleton),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK ((last_event_id IS NULL AND last_sequence=0) OR (last_event_id IS NOT NULL AND last_sequence>0))
)
/
INSERT INTO oauth_resource_use_global (singleton,last_event_id,last_sequence) VALUES (1,NULL,0)
/
CREATE TRIGGER ORACLE_CHANGED_A5C511A67500 BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_RESOURCE_USE_BINDINGS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_81EE148C8B67 BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_RESOURCE_USE_CURRENT BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_7A75B5A7882B BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_RESOURCE_USE_GLOBAL BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_9038B9B4B5EB BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_RESOURCE_USE_PROJECTION_STATE BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
