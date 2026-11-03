-- Current routing Profile coordinates; canonical events remain authoritative.
-- Explicit maintenance validates history and completes this derived projection.
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (routing_profile_id VARCHAR2(39 CHAR) GENERATED ALWAYS AS (CASE WHEN source=''kernel.profile.routing_presets'' THEN JSON_VALUE(payload_json, ''$.profile_id.stringOnly()'' RETURNING VARCHAR2(39) NULL ON ERROR) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
CREATE INDEX routing_profile_events_idx ON events (routing_profile_id,sequence)
/
CREATE TABLE routing_profile_heads (
    profile_id VARCHAR2(39 BYTE) NOT NULL CHECK (LENGTH(profile_id)<=39),
    status VARCHAR2(7 BYTE) NOT NULL CHECK (LENGTH(status)<=7),
    creation_event_id VARCHAR2(512 BYTE) NOT NULL CHECK (LENGTH(creation_event_id)<=36),
    current_event_id VARCHAR2(512 BYTE) NOT NULL CHECK (LENGTH(current_event_id)<=36),
    PRIMARY KEY (profile_id),
    UNIQUE (creation_event_id),
    UNIQUE (current_event_id),
    FOREIGN KEY (creation_event_id) REFERENCES events(id),
    FOREIGN KEY (current_event_id) REFERENCES events(id),
    CHECK (status IN ('active','deleted'))
)
/
CREATE INDEX routing_profile_heads_page_idx ON routing_profile_heads (status,profile_id)
/
CREATE INDEX routing_profiles_page_idx ON routing_profiles (status,profile_id)
/
CREATE TABLE routing_profile_projection_state (
    singleton NUMBER(19,0) NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    format_version NUMBER(19,0) NOT NULL CHECK (format_version BETWEEN 1 AND 1),
    complete NUMBER(19,0) NOT NULL CHECK (complete BETWEEN 0 AND 1),
    PRIMARY KEY (singleton)
)
/
INSERT INTO routing_profile_projection_state (singleton,format_version,complete) VALUES (1,1,0)
/
CREATE TABLE routing_profile_global (
    singleton NUMBER(19,0) NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    last_event_id VARCHAR2(512 BYTE) CHECK (LENGTH(last_event_id)<=36),
    last_sequence NUMBER(19,0) NOT NULL CHECK (last_sequence BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY (singleton),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK ((last_event_id IS NULL AND last_sequence=0) OR (last_event_id IS NOT NULL AND last_sequence>0))
)
/
INSERT INTO routing_profile_global (singleton,last_event_id,last_sequence) VALUES (1,NULL,0)
/
CREATE TRIGGER ORACLE_CHANGED_EF16B530BCF7 BEFORE INSERT OR UPDATE OR DELETE ON ROUTING_PROFILE_GLOBAL BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_0A258FA139CE BEFORE INSERT OR UPDATE OR DELETE ON ROUTING_PROFILE_HEADS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_DB54EEC52B8A BEFORE INSERT OR UPDATE OR DELETE ON ROUTING_PROFILE_PROJECTION_STATE BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
