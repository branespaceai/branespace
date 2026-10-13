CREATE TABLE jobs (
    id VARCHAR2(36 BYTE) PRIMARY KEY,
    job_type CLOB NOT NULL,
    job_type_key RAW(32) NOT NULL,
    state VARCHAR2(9 BYTE) NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT),
    created_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    updated_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
CREATE INDEX jobs_created_idx ON jobs(created_at, id)
/
CREATE INDEX jobs_type_created_idx ON jobs(job_type_key, created_at, id)
/
CREATE TABLE runs (
    id VARCHAR2(36 BYTE) PRIMARY KEY,
    job_id VARCHAR2(36 BYTE) NOT NULL REFERENCES jobs(id),
    state VARCHAR2(9 BYTE) NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    created_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    updated_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
CREATE INDEX runs_job_created_idx ON runs(job_id, created_at, id)
/
CREATE TABLE moves (
    id VARCHAR2(36 BYTE) PRIMARY KEY,
    run_id VARCHAR2(36 BYTE) NOT NULL REFERENCES runs(id),
    sequence NUMBER(19) NOT NULL CHECK (sequence BETWEEN 1 AND 9223372036854775807),
    move_type CLOB NOT NULL,
    state VARCHAR2(9 BYTE) NOT NULL CHECK (state IN ('pending','running','completed','failed','skipped')),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT),
    created_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    updated_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    UNIQUE (run_id, sequence)
)
/
