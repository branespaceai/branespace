-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE notifications (
    notification_id VARCHAR(256) PRIMARY KEY,
    source_kind VARCHAR(6) NOT NULL CHECK (source_kind IN ('kernel','plugin')),
    source_id VARCHAR(256) NOT NULL,
    source_key VARCHAR(128) NOT NULL,
    source_scope LONGTEXT NOT NULL,
    release_id LONGTEXT NOT NULL,
    title VARCHAR(160) NOT NULL,
    body LONGTEXT NOT NULL,
    severity VARCHAR(7) NOT NULL CHECK (severity IN ('info','success','warning','error')),
    evidence_json LONGTEXT NOT NULL CHECK (JSON_VALID(evidence_json)=1),
    published_event_sequence BIGINT NOT NULL UNIQUE,
    UNIQUE (source_kind,source_id,source_key),
    FOREIGN KEY (notification_id) REFERENCES branes(id),
    FOREIGN KEY (published_event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE notification_attention (
    notification_id VARCHAR(256) PRIMARY KEY,
    recipient_scope VARCHAR(14) NOT NULL CHECK (recipient_scope='local.operator'),
    read_event_sequence BIGINT,
    dismissed_event_sequence BIGINT,
    revision TINYINT NOT NULL CHECK (revision BETWEEN 1 AND 3),
    last_event_sequence BIGINT NOT NULL,
    CHECK (dismissed_event_sequence IS NULL OR read_event_sequence IS NOT NULL),
    CHECK (read_event_sequence IS NULL OR read_event_sequence<=last_event_sequence),
    CHECK (dismissed_event_sequence IS NULL OR dismissed_event_sequence=last_event_sequence),
    FOREIGN KEY (notification_id) REFERENCES notifications(notification_id),
    FOREIGN KEY (read_event_sequence) REFERENCES events(sequence),
    FOREIGN KEY (dismissed_event_sequence) REFERENCES events(sequence),
    FOREIGN KEY (last_event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX notification_inbox_idx ON notification_attention ((CASE WHEN dismissed_event_sequence IS NULL THEN notification_id END))
/
CREATE INDEX notification_unread_idx ON notification_attention ((CASE WHEN read_event_sequence IS NULL AND dismissed_event_sequence IS NULL THEN notification_id END))
/
CREATE INDEX notification_last_event_idx ON notification_attention (last_event_sequence)
/
CREATE TABLE notification_projection (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    event_sequence BIGINT DEFAULT 0 NOT NULL CHECK (event_sequence>=0),
    notice_count BIGINT DEFAULT 0 NOT NULL CHECK (notice_count>=0),
    inbox_count BIGINT DEFAULT 0 NOT NULL CHECK (inbox_count>=0),
    unread_count BIGINT DEFAULT 0 NOT NULL CHECK (unread_count>=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO notification_projection(singleton) VALUES (1)
/
