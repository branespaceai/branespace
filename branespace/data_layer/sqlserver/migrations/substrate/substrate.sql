CREATE TABLE core_write_serialization (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton = 1),
    event_head BIGINT NOT NULL CHECK (event_head BETWEEN 0 AND 9223372036854775807)
)
/
INSERT INTO core_write_serialization VALUES (1, 0)
/
CREATE TABLE events (
    sequence BIGINT NOT NULL DEFAULT 0 PRIMARY KEY NONCLUSTERED CHECK (sequence BETWEEN 1 AND 9223372036854775807),
    id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (id = TRIM(id)),
    event_type nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (event_type = TRIM(event_type)),
    actor_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (actor_id = TRIM(actor_id)),
    source nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (source = TRIM(source)),
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL
)
/
CREATE UNIQUE INDEX events_u1 ON events(id)
/
CREATE INDEX events_event_type_idx ON events (event_type)
/
CREATE TABLE branes (
    id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (id = TRIM(id)),
    brane_type nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (brane_type = TRIM(brane_type)),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE INDEX branes_type_created_idx ON branes (brane_type,
    created_at)
/
CREATE TABLE relations (
    id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    relation_type nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    weight float DEFAULT 1 NOT NULL CHECK (weight >= 0 AND weight <= 1.7976931348623157e308),
    schema_version BIGINT DEFAULT 1 NOT NULL CHECK (schema_version > 0),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE TABLE relation_participants (
    relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    position BIGINT NOT NULL CHECK (position > 0),
    role nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    target_type nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (target_type IN (
        'brane', 'event', 'job', 'run', 'move', 'object', 'plugin', 'capability', 'policy', 'device'
    )),
    target_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED (relation_id, position),
    participant_identity AS CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),CONCAT(LEN(relation_id),N':',relation_id,LEN(target_type),N':',target_type,LEN(target_id),N':',target_id)))) PERSISTED,
    FOREIGN KEY (relation_id) REFERENCES relations(id) ON DELETE CASCADE
)
/
CREATE UNIQUE INDEX relation_participant_identity ON relation_participants(participant_identity)
/
CREATE INDEX relation_participants_target_idx ON relation_participants (target_type,
    target_id)
/
