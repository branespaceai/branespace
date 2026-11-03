-- Maintenance-owned current schema witness; canonical storage events remain authoritative.
CREATE TABLE core_schema_current (
    singleton INTEGER NOT NULL CHECK ((singleton IS NULL OR typeof(singleton)='integer') AND singleton BETWEEN 1 AND 1),
    format_version INTEGER NOT NULL CHECK ((format_version IS NULL OR typeof(format_version)='integer') AND format_version BETWEEN 1 AND 1),
    revision INTEGER NOT NULL CHECK ((revision IS NULL OR typeof(revision)='integer') AND revision BETWEEN 0 AND 9223372036854775807),
    complete INTEGER NOT NULL CHECK ((complete IS NULL OR typeof(complete)='integer') AND complete BETWEEN 0 AND 1),
    store_id TEXT COLLATE BINARY CHECK (length(store_id) BETWEEN 1 AND 39),
    initialization_event_id TEXT COLLATE BINARY CHECK (length(initialization_event_id) BETWEEN 1 AND 39),
    source_event_id TEXT COLLATE BINARY CHECK (length(source_event_id) BETWEEN 1 AND 39),
    migration_digest TEXT COLLATE BINARY CHECK (length(migration_digest)=64 AND migration_digest NOT GLOB '*[^0-9a-f]*'),
    migration_count INTEGER CHECK ((migration_count IS NULL OR typeof(migration_count)='integer') AND migration_count BETWEEN 1 AND 9223372036854775807),
    terminal_version TEXT COLLATE BINARY CHECK (length(terminal_version) BETWEEN 1 AND 40),
    terminal_checksum TEXT COLLATE BINARY CHECK (length(terminal_checksum)=64 AND terminal_checksum NOT GLOB '*[^0-9a-f]*'),
    PRIMARY KEY (singleton),
    FOREIGN KEY (initialization_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (complete=0 OR (store_id IS NOT NULL AND initialization_event_id IS NOT NULL AND source_event_id IS NOT NULL AND migration_digest IS NOT NULL AND migration_count IS NOT NULL AND terminal_version IS NOT NULL AND terminal_checksum IS NOT NULL))
);

INSERT INTO core_schema_current (singleton,format_version,revision,complete) VALUES (1,1,0,0);

