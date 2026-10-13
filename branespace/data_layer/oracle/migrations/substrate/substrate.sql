-- Initial native substrate slice. Slash-only lines delimit Oracle statements.
-- No startup factory currently admits this incomplete Core schema.
CREATE TABLE core_write_serialization (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton = 1),
    event_head NUMBER(19) NOT NULL CHECK (event_head BETWEEN 0 AND 9223372036854775807)
)
/
INSERT INTO core_write_serialization VALUES (1, 0)
/
CREATE TABLE events (
    sequence NUMBER(19) PRIMARY KEY CHECK (sequence BETWEEN 1 AND 9223372036854775807),
    id VARCHAR2(512 CHAR) NOT NULL UNIQUE CHECK (id = TRIM(id)),
    event_type VARCHAR2(512 CHAR) NOT NULL CHECK (event_type = TRIM(event_type)),
    actor_id VARCHAR2(512 CHAR) CHECK (actor_id = TRIM(actor_id)),
    source VARCHAR2(512 CHAR) NOT NULL CHECK (source = TRIM(source)),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT),
    created_at VARCHAR2(24 CHAR) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
CREATE INDEX events_event_type_idx ON events(event_type)
/
CREATE TRIGGER events_order_insert BEFORE INSERT ON events FOR EACH ROW
BEGIN
    UPDATE core_write_serialization SET event_head = event_head + 1
        WHERE singleton = 1 RETURNING event_head INTO :NEW.sequence;
    IF SQL%ROWCOUNT != 1 THEN
        RAISE_APPLICATION_ERROR(-20001, 'Core event ordering is unavailable');
    END IF;
END;
/
CREATE TRIGGER events_append_only BEFORE UPDATE OR DELETE ON events
BEGIN
    RAISE_APPLICATION_ERROR(-20002, 'Events are append-only');
END;
/
CREATE TABLE branes (
    id VARCHAR2(512 CHAR) PRIMARY KEY CHECK (id = TRIM(id)),
    brane_type VARCHAR2(512 CHAR) NOT NULL CHECK (brane_type = TRIM(brane_type)),
    source_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES events(id),
    created_at VARCHAR2(24 CHAR) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
CREATE INDEX branes_type_created_idx ON branes(brane_type, created_at)
/
CREATE TABLE relations (
    id VARCHAR2(512 CHAR) PRIMARY KEY,
    relation_type VARCHAR2(512 CHAR) NOT NULL,
    source_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES events(id),
    created_at VARCHAR2(24 CHAR) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    weight BINARY_DOUBLE DEFAULT 1 NOT NULL CHECK (weight >= 0 AND weight < BINARY_DOUBLE_INFINITY),
    schema_version NUMBER(19) DEFAULT 1 NOT NULL CHECK (schema_version > 0)
)
/
CREATE TABLE relation_participants (
    relation_id VARCHAR2(512 CHAR) NOT NULL REFERENCES relations(id) ON DELETE CASCADE,
    position NUMBER(19) NOT NULL CHECK (position > 0),
    role VARCHAR2(512 CHAR) NOT NULL,
    target_type VARCHAR2(24 CHAR) NOT NULL CHECK (target_type IN (
        'brane', 'event', 'job', 'run', 'move', 'object', 'plugin', 'capability', 'policy', 'device'
    )),
    target_id VARCHAR2(512 CHAR) NOT NULL,
    PRIMARY KEY (relation_id, position),
    UNIQUE (relation_id, target_type, target_id)
)
/
CREATE INDEX relation_participants_target_idx ON relation_participants(target_type, target_id)
/
CREATE TRIGGER relation_participant_brane BEFORE INSERT OR UPDATE ON relation_participants
FOR EACH ROW
DECLARE present NUMBER;
BEGIN
    IF :NEW.target_type = 'brane' THEN
        SELECT COUNT(*) INTO present FROM branes WHERE id = :NEW.target_id;
        IF present != 1 THEN
            RAISE_APPLICATION_ERROR(-20003, 'Brane participant target is unavailable');
        END IF;
    END IF;
END;
/
