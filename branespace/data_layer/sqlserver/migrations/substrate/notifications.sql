CREATE TABLE notifications (
    notification_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    source_kind nvarchar(6) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (source_kind IN ('kernel','plugin')),
    source_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_key nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_scope nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    release_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    title nvarchar(160) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    body nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    severity nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (severity IN ('info','success','warning','error')),
    evidence_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(evidence_json,VALUE)=1),
    published_event_sequence BIGINT NOT NULL,
    FOREIGN KEY (notification_id) REFERENCES branes(id),
    FOREIGN KEY (published_event_sequence) REFERENCES events(sequence),
    CHECK (DATALENGTH(notification_id)<=512)
)
/
CREATE UNIQUE INDEX notifications_u1 ON notifications(published_event_sequence)
/
CREATE UNIQUE INDEX notifications_u2 ON notifications(source_kind,source_id,source_key)
/
CREATE TABLE notification_attention (
    notification_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    recipient_scope nvarchar(14) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (recipient_scope='local.operator'),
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
    FOREIGN KEY (last_event_sequence) REFERENCES events(sequence),
    CHECK (DATALENGTH(notification_id)<=512)
)
/
CREATE INDEX notification_inbox_idx ON notification_attention(notification_id) WHERE dismissed_event_sequence IS NULL
/
CREATE INDEX notification_unread_idx ON notification_attention(notification_id) WHERE read_event_sequence IS NULL AND dismissed_event_sequence IS NULL
/
CREATE INDEX notification_last_event_idx ON notification_attention (last_event_sequence)
/
CREATE TABLE notification_projection (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    event_sequence BIGINT DEFAULT 0 NOT NULL CHECK (event_sequence>=0),
    notice_count BIGINT DEFAULT 0 NOT NULL CHECK (notice_count>=0),
    inbox_count BIGINT DEFAULT 0 NOT NULL CHECK (inbox_count>=0),
    unread_count BIGINT DEFAULT 0 NOT NULL CHECK (unread_count>=0)
)
/
INSERT INTO notification_projection(singleton) VALUES (1)
/
