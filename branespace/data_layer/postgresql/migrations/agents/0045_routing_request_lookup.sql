-- Locate canonical routing requests independently of their mutable attempt projection.
CREATE INDEX events_correlation_request_key_digest ON events(((payload_json::jsonb->>'request_key_digest') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'request_key_digest')='string';
