CREATE TABLE jobs (
    id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    job_type nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    job_type_key BINARY(32) NOT NULL,
    state nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL
)
/
CREATE INDEX jobs_created_idx ON jobs (created_at,
    id)
/
CREATE INDEX jobs_type_created_idx ON jobs (job_type_key,
    created_at,
    id)
/
CREATE TABLE runs (
    id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(id)
)
/
CREATE INDEX runs_job_created_idx ON runs (job_id,
    created_at,
    id)
/
CREATE TABLE moves (
    id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    run_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    sequence BIGINT NOT NULL CHECK (sequence BETWEEN 1 AND 9223372036854775807),
    move_type nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('pending','running','completed','failed','skipped')),
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(id)
)
/
CREATE UNIQUE INDEX moves_u1 ON moves(run_id,sequence)
/
