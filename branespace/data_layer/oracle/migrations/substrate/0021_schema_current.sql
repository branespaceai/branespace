-- Maintenance-owned current schema witness; canonical storage events remain authoritative.
CREATE TABLE core_schema_current (
    singleton NUMBER(19,0) NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    format_version NUMBER(19,0) NOT NULL CHECK (format_version BETWEEN 1 AND 1),
    revision NUMBER(19,0) NOT NULL CHECK (revision BETWEEN 0 AND 9223372036854775807),
    complete NUMBER(19,0) NOT NULL CHECK (complete BETWEEN 0 AND 1),
    store_id VARCHAR2(39 BYTE) CHECK (LENGTH(store_id) BETWEEN 1 AND 39),
    initialization_event_id VARCHAR2(512 BYTE) CHECK (LENGTH(initialization_event_id) BETWEEN 1 AND 39),
    source_event_id VARCHAR2(512 BYTE) CHECK (LENGTH(source_event_id) BETWEEN 1 AND 39),
    migration_digest VARCHAR2(64 BYTE) CHECK (REGEXP_LIKE(migration_digest, '^[0-9a-f]{64}$', 'c')),
    migration_count NUMBER(19,0) CHECK (migration_count BETWEEN 1 AND 9223372036854775807),
    terminal_version VARCHAR2(40 BYTE) CHECK (LENGTH(terminal_version) BETWEEN 1 AND 40),
    terminal_checksum VARCHAR2(64 BYTE) CHECK (REGEXP_LIKE(terminal_checksum, '^[0-9a-f]{64}$', 'c')),
    PRIMARY KEY (singleton),
    FOREIGN KEY (initialization_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (complete=0 OR (store_id IS NOT NULL AND initialization_event_id IS NOT NULL AND source_event_id IS NOT NULL AND migration_digest IS NOT NULL AND migration_count IS NOT NULL AND terminal_version IS NOT NULL AND terminal_checksum IS NOT NULL))
)
/
INSERT INTO core_schema_current (singleton,format_version,revision,complete) VALUES (1,1,0,0)
/
CREATE TRIGGER ORACLE_CHANGED_80FE85CBD15F BEFORE INSERT OR UPDATE OR DELETE ON CORE_SCHEMA_CURRENT BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
