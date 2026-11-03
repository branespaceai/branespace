-- Maintenance-owned current schema witness; canonical storage events remain authoritative.
CREATE TABLE core_schema_current (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    format_version BIGINT NOT NULL CHECK (format_version BETWEEN 1 AND 1),
    revision BIGINT NOT NULL CHECK (revision BETWEEN 0 AND 9223372036854775807),
    complete BIGINT NOT NULL CHECK (complete BETWEEN 0 AND 1),
    store_id TEXT COLLATE "C" CHECK (length(store_id) BETWEEN 1 AND 39),
    initialization_event_id TEXT COLLATE "C" CHECK (length(initialization_event_id) BETWEEN 1 AND 39),
    source_event_id TEXT COLLATE "C" CHECK (length(source_event_id) BETWEEN 1 AND 39),
    migration_digest TEXT COLLATE "C" CHECK (migration_digest ~ '^[0-9a-f]{64}$'),
    migration_count BIGINT CHECK (migration_count BETWEEN 1 AND 9223372036854775807),
    terminal_version TEXT COLLATE "C" CHECK (length(terminal_version) BETWEEN 1 AND 40),
    terminal_checksum TEXT COLLATE "C" CHECK (terminal_checksum ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (singleton),
    FOREIGN KEY (initialization_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (complete=0 OR (store_id IS NOT NULL AND initialization_event_id IS NOT NULL AND source_event_id IS NOT NULL AND migration_digest IS NOT NULL AND migration_count IS NOT NULL AND terminal_version IS NOT NULL AND terminal_checksum IS NOT NULL))
);

INSERT INTO core_schema_current (singleton,format_version,revision,complete) VALUES (1,1,0,0);

