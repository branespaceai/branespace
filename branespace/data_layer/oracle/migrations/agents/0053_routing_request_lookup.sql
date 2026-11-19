-- Locate canonical routing requests independently of their mutable attempt projection.
CREATE INDEX events_correlation_request_key_digest ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.request_key_digest.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.request_key_digest.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/
