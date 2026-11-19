-- Locate canonical routing requests independently of their mutable attempt projection.
CREATE INDEX events_correlation_request_key_digest ON events(json_extract(payload_json,'$.request_key_digest'),event_type,sequence) WHERE json_type(payload_json,'$.request_key_digest')='text';
