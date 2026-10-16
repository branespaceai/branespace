CREATE TABLE notifications (
    notification_id TEXT NOT NULL PRIMARY KEY REFERENCES branes(id),
    source_kind TEXT NOT NULL CHECK(source_kind IN ('kernel','plugin')),
    source_id TEXT NOT NULL CHECK(length(source_id) BETWEEN 1 AND 256),
    source_key TEXT NOT NULL CHECK(length(source_key) BETWEEN 1 AND 128),
    source_scope TEXT NOT NULL CHECK(length(source_scope) <= 256),
    release_id TEXT NOT NULL CHECK(length(release_id) <= 256),
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 160),
    body TEXT NOT NULL CHECK(length(body) <= 2000),
    severity TEXT NOT NULL CHECK(severity IN ('info','success','warning','error')),
    evidence_json TEXT NOT NULL CHECK(json_valid(evidence_json)
        AND json_type(evidence_json)='array' AND json_array_length(evidence_json)<=8),
    published_event_sequence INTEGER NOT NULL UNIQUE REFERENCES events(sequence),
    UNIQUE(source_kind,source_id,source_key)
);

CREATE TABLE notification_attention (
    notification_id TEXT NOT NULL PRIMARY KEY REFERENCES notifications(notification_id),
    recipient_scope TEXT NOT NULL CHECK(recipient_scope='local.operator'),
    read_event_sequence INTEGER REFERENCES events(sequence),
    dismissed_event_sequence INTEGER REFERENCES events(sequence),
    revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 3),
    last_event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    CHECK(dismissed_event_sequence IS NULL OR read_event_sequence IS NOT NULL),
    CHECK(read_event_sequence IS NULL OR read_event_sequence<=last_event_sequence),
    CHECK(dismissed_event_sequence IS NULL OR dismissed_event_sequence=last_event_sequence)
);

CREATE INDEX notification_inbox_idx ON notification_attention(notification_id)
    WHERE dismissed_event_sequence IS NULL;
CREATE INDEX notification_unread_idx ON notification_attention(notification_id)
    WHERE read_event_sequence IS NULL AND dismissed_event_sequence IS NULL;
CREATE INDEX notification_last_event_idx ON notification_attention(last_event_sequence);

CREATE TABLE notification_projection (
    singleton INTEGER NOT NULL PRIMARY KEY CHECK(singleton=1),
    event_sequence INTEGER NOT NULL DEFAULT 0 CHECK(event_sequence>=0),
    notice_count INTEGER NOT NULL DEFAULT 0 CHECK(notice_count>=0),
    inbox_count INTEGER NOT NULL DEFAULT 0 CHECK(inbox_count>=0),
    unread_count INTEGER NOT NULL DEFAULT 0 CHECK(unread_count>=0)
);
INSERT INTO notification_projection(singleton) VALUES(1);

CREATE INDEX notification_canonical_sequence_idx ON events(sequence)
    WHERE source='kernel.notifications';
