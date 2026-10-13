-- Rebuildable operational facts; canonical events and typed relations retain authority.
CREATE TABLE operational_failures (
    failure_id VARCHAR2(512 BYTE) PRIMARY KEY REFERENCES branes(id),
    problem_key VARCHAR2(512 BYTE) NOT NULL,
    active NUMBER(1) NOT NULL CHECK (active IN (0,1)),
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT)
)
/
CREATE UNIQUE INDEX operational_active_key ON operational_failures (
    CASE WHEN active=1 THEN problem_key END
)
/
CREATE INDEX operational_active_page ON operational_failures(active,failure_id)
/
CREATE INDEX operational_problem_history ON operational_failures(problem_key,event_sequence DESC)
/
CREATE INDEX operational_latest_event ON operational_failures(event_sequence)
/
CREATE TABLE operational_failure_observations (
    receipt_id VARCHAR2(512 BYTE) PRIMARY KEY,
    event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT)
)
/
CREATE TABLE operational_failure_requests (
    request_id VARCHAR2(512 BYTE) PRIMARY KEY,
    failure_id VARCHAR2(512 BYTE) NOT NULL REFERENCES branes(id),
    event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT)
)
/
CREATE TABLE operational_failure_projection (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    event_sequence NUMBER(19) DEFAULT 0 NOT NULL CHECK (event_sequence>=0),
    episode_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (episode_count>=0),
    active_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (active_count>=0),
    observation_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (observation_count>=0),
    request_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (request_count>=0)
)
/
INSERT INTO operational_failure_projection(singleton) VALUES (1)
/
CREATE INDEX operational_event_watermark ON events(source,sequence)
/
