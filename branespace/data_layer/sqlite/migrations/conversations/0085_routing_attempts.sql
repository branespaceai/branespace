CREATE TABLE conversation_routing_attempts (
    attempt_id TEXT PRIMARY KEY REFERENCES branes(id),
    conversation_id TEXT NOT NULL REFERENCES branes(id),
    request_key_digest TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL,
    turn_id TEXT UNIQUE REFERENCES branes(id),
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    payload_json TEXT NOT NULL
);
CREATE UNIQUE INDEX conversation_routing_active
ON conversation_routing_attempts(conversation_id)
WHERE state IN ('reserved', 'classifying', 'selected', 'dispatching');
CREATE INDEX routing_attempt_event_lineage
ON events(json_extract(payload_json, '$.attempt_id'), sequence)
WHERE source = 'kernel.profile_routing'
AND event_type = 'kernel.profile_routing.attempt.updated';
