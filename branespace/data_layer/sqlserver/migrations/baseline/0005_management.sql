CREATE TABLE managed_namespace_history (
    revision BIGINT IDENTITY(1,1) PRIMARY KEY NONCLUSTERED,
    store_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    generation BIGINT NOT NULL CHECK (generation>=0),
    phase nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (phase IN ('ready','draining','migrating','recovery')),
    schema_checksum nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
)
/
CREATE TABLE managed_migration_steps (
    revision BIGINT IDENTITY(1,1) PRIMARY KEY NONCLUSTERED,
    step_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    checksum nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    outcome nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (outcome IN ('started','applied'))
)
/
