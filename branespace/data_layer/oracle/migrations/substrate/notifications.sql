-- Local-operator inbox; no managed-recipient delivery is admitted.
CREATE TABLE notifications (
    notification_id VARCHAR2(256 BYTE) PRIMARY KEY REFERENCES branes(id),
    source_kind VARCHAR2(6 BYTE) NOT NULL CHECK (source_kind IN ('kernel','plugin')),
    source_id VARCHAR2(256 BYTE) NOT NULL,
    source_key VARCHAR2(128 BYTE) NOT NULL,
    source_scope CLOB NOT NULL,
    release_id CLOB NOT NULL,
    title VARCHAR2(160 CHAR) NOT NULL,
    body CLOB NOT NULL,
    severity VARCHAR2(7 BYTE) NOT NULL CHECK (severity IN ('info','success','warning','error')),
    evidence_json CLOB NOT NULL CHECK (evidence_json IS JSON STRICT),
    published_event_sequence NUMBER(19) NOT NULL UNIQUE REFERENCES events(sequence),
    UNIQUE (source_kind,source_id,source_key)
)
/
CREATE TABLE notification_attention (
    notification_id VARCHAR2(256 BYTE) PRIMARY KEY REFERENCES notifications(notification_id),
    recipient_scope VARCHAR2(14 BYTE) NOT NULL CHECK (recipient_scope='local.operator'),
    read_event_sequence NUMBER(19) REFERENCES events(sequence),
    dismissed_event_sequence NUMBER(19) REFERENCES events(sequence),
    revision NUMBER(1) NOT NULL CHECK (revision BETWEEN 1 AND 3),
    last_event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    CHECK (dismissed_event_sequence IS NULL OR read_event_sequence IS NOT NULL),
    CHECK (read_event_sequence IS NULL OR read_event_sequence<=last_event_sequence),
    CHECK (dismissed_event_sequence IS NULL OR dismissed_event_sequence=last_event_sequence)
)
/
CREATE INDEX notification_inbox_idx ON notification_attention (
    CASE WHEN dismissed_event_sequence IS NULL THEN notification_id END
)
/
CREATE INDEX notification_unread_idx ON notification_attention (
    CASE WHEN read_event_sequence IS NULL AND dismissed_event_sequence IS NULL THEN notification_id END
)
/
CREATE INDEX notification_last_event_idx ON notification_attention(last_event_sequence)
/
CREATE TABLE notification_projection (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    event_sequence NUMBER(19) DEFAULT 0 NOT NULL CHECK (event_sequence>=0),
    notice_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (notice_count>=0),
    inbox_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (inbox_count>=0),
    unread_count NUMBER(19) DEFAULT 0 NOT NULL CHECK (unread_count>=0)
)
/
INSERT INTO notification_projection(singleton) VALUES (1)
/
