-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE operational_failures (
    failure_id VARCHAR(512) PRIMARY KEY,
    problem_key VARCHAR(512) NOT NULL,
    active TINYINT NOT NULL CHECK (active IN (0,1)),
    revision BIGINT NOT NULL CHECK (revision>0),
    event_sequence BIGINT NOT NULL,
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    FOREIGN KEY (failure_id) REFERENCES branes(id),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX operational_active_key ON operational_failures ((CASE WHEN active=1 THEN problem_key END))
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
    receipt_id VARCHAR(512) PRIMARY KEY,
    event_sequence BIGINT NOT NULL,
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE operational_failure_requests (
    request_id VARCHAR(512) PRIMARY KEY,
    failure_id VARCHAR(512) NOT NULL,
    event_sequence BIGINT NOT NULL,
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    FOREIGN KEY (failure_id) REFERENCES branes(id),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE operational_failure_projection (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    event_sequence BIGINT DEFAULT 0 NOT NULL CHECK (event_sequence>=0),
    episode_count BIGINT DEFAULT 0 NOT NULL CHECK (episode_count>=0),
    active_count BIGINT DEFAULT 0 NOT NULL CHECK (active_count>=0),
    observation_count BIGINT DEFAULT 0 NOT NULL CHECK (observation_count>=0),
    request_count BIGINT DEFAULT 0 NOT NULL CHECK (request_count>=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO operational_failure_projection(singleton) VALUES (1)
/
CREATE INDEX operational_event_watermark ON events (source,
    sequence)
/
