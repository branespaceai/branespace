-- Maintenance-owned current schema witness; canonical storage events remain authoritative.
CREATE TABLE core_schema_current (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    format_version BIGINT NOT NULL CHECK (format_version BETWEEN 1 AND 1),
    revision BIGINT NOT NULL CHECK (revision BETWEEN 0 AND 9223372036854775807),
    complete BIGINT NOT NULL CHECK (complete BETWEEN 0 AND 1),
    store_id nvarchar(39) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(store_id) BETWEEN 1 AND 78),
    initialization_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(initialization_event_id) BETWEEN 1 AND 78),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(source_event_id) BETWEEN 1 AND 78),
    migration_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (REGEXP_LIKE(migration_digest, '^[0-9a-f]{64}$', 'c')),
    migration_count BIGINT CHECK (migration_count BETWEEN 1 AND 9223372036854775807),
    terminal_version nvarchar(40) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(terminal_version) BETWEEN 1 AND 80),
    terminal_checksum nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (REGEXP_LIKE(terminal_checksum, '^[0-9a-f]{64}$', 'c')),
    PRIMARY KEY NONCLUSTERED (singleton),
    FOREIGN KEY (initialization_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (complete=0 OR (store_id IS NOT NULL AND initialization_event_id IS NOT NULL AND source_event_id IS NOT NULL AND migration_digest IS NOT NULL AND migration_count IS NOT NULL AND terminal_version IS NOT NULL AND terminal_checksum IS NOT NULL))
)
/
INSERT INTO core_schema_current (singleton,format_version,revision,complete) VALUES (1,1,0,0)
/
CREATE TRIGGER core_changed_c3f776ce235d4630 ON core_schema_current AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
