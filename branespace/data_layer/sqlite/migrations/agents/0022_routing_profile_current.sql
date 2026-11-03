-- Current routing Profile coordinates; canonical events remain authoritative.
-- Explicit maintenance validates history and completes this derived projection.
CREATE TABLE routing_profile_heads (
    profile_id TEXT COLLATE BINARY NOT NULL CHECK (length(profile_id)<=39),
    status TEXT COLLATE BINARY NOT NULL CHECK (length(status)<=7),
    creation_event_id TEXT COLLATE BINARY NOT NULL CHECK (length(creation_event_id)<=36),
    current_event_id TEXT COLLATE BINARY NOT NULL CHECK (length(current_event_id)<=36),
    PRIMARY KEY (profile_id),
    UNIQUE (creation_event_id),
    UNIQUE (current_event_id),
    FOREIGN KEY (creation_event_id) REFERENCES events(id),
    FOREIGN KEY (current_event_id) REFERENCES events(id),
    CHECK (status IN ('active','deleted'))
);

CREATE INDEX routing_profile_heads_page_idx ON routing_profile_heads (status,profile_id);

CREATE INDEX routing_profiles_page_idx ON routing_profiles (status,profile_id);

CREATE TABLE routing_profile_projection_state (
    singleton INTEGER NOT NULL CHECK (typeof(singleton)='integer' AND singleton BETWEEN 1 AND 1),
    format_version INTEGER NOT NULL CHECK (typeof(format_version)='integer' AND format_version BETWEEN 1 AND 1),
    complete INTEGER NOT NULL CHECK (typeof(complete)='integer' AND complete BETWEEN 0 AND 1),
    PRIMARY KEY (singleton)
);

INSERT INTO routing_profile_projection_state (singleton,format_version,complete) VALUES (1,1,0);

CREATE TABLE routing_profile_global (
    singleton INTEGER NOT NULL CHECK (typeof(singleton)='integer' AND singleton BETWEEN 1 AND 1),
    last_event_id TEXT COLLATE BINARY CHECK (length(last_event_id)<=36),
    last_sequence INTEGER NOT NULL CHECK (typeof(last_sequence)='integer' AND last_sequence BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY (singleton),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK ((last_event_id IS NULL AND last_sequence=0) OR (last_event_id IS NOT NULL AND last_sequence>0))
);

INSERT INTO routing_profile_global (singleton,last_event_id,last_sequence) VALUES (1,NULL,0);

