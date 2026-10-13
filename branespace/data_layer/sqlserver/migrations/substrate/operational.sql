CREATE TABLE operational_failures (
    failure_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    problem_key nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    active TINYINT NOT NULL CHECK (active IN (0,1)),
    revision BIGINT NOT NULL CHECK (revision>0),
    event_sequence BIGINT NOT NULL,
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    FOREIGN KEY (failure_id) REFERENCES branes(id),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
)
/
CREATE UNIQUE INDEX operational_active_key ON operational_failures(problem_key) WHERE active=1
/
CREATE INDEX operational_active_page ON operational_failures (active,
    failure_id)
/
CREATE INDEX operational_problem_history ON operational_failures (problem_key,
    event_sequence DESC)
/
CREATE INDEX operational_latest_event ON operational_failures (event_sequence)
/
CREATE TABLE operational_failure_observations (
    receipt_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    event_sequence BIGINT NOT NULL,
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
)
/
CREATE TABLE operational_failure_requests (
    request_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    failure_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    event_sequence BIGINT NOT NULL,
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    FOREIGN KEY (failure_id) REFERENCES branes(id),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
)
/
CREATE TABLE operational_failure_projection (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    event_sequence BIGINT DEFAULT 0 NOT NULL CHECK (event_sequence>=0),
    episode_count BIGINT DEFAULT 0 NOT NULL CHECK (episode_count>=0),
    active_count BIGINT DEFAULT 0 NOT NULL CHECK (active_count>=0),
    observation_count BIGINT DEFAULT 0 NOT NULL CHECK (observation_count>=0),
    request_count BIGINT DEFAULT 0 NOT NULL CHECK (request_count>=0)
)
/
INSERT INTO operational_failure_projection(singleton) VALUES (1)
/
CREATE INDEX operational_event_watermark ON events (source,
    sequence)
/
