-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE jobs (
    id VARCHAR(36) PRIMARY KEY,
    job_type LONGTEXT NOT NULL,
    job_type_key BINARY(32) NOT NULL,
    state VARCHAR(9) NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    updated_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX jobs_created_idx ON jobs (created_at,
    id)
/
CREATE INDEX jobs_type_created_idx ON jobs (job_type_key,
    created_at,
    id)
/
CREATE TABLE runs (
    id VARCHAR(36) PRIMARY KEY,
    job_id VARCHAR(36) NOT NULL,
    state VARCHAR(9) NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    updated_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX runs_job_created_idx ON runs (job_id,
    created_at,
    id)
/
CREATE TABLE moves (
    id VARCHAR(36) PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL,
    sequence BIGINT NOT NULL CHECK (sequence BETWEEN 1 AND 9223372036854775807),
    move_type LONGTEXT NOT NULL,
    state VARCHAR(9) NOT NULL CHECK (state IN ('pending','running','completed','failed','skipped')),
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    updated_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    UNIQUE (run_id, sequence),
    FOREIGN KEY (run_id) REFERENCES runs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
