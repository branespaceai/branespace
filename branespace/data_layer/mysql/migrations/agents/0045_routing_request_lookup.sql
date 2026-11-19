-- Locate canonical routing requests independently of their mutable attempt projection.
ALTER TABLE events ADD COLUMN correlation_request_key_digest BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.request_key_digest')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.request_key_digest')),256)) END END) STORED
/
CREATE INDEX events_correlation_request_key_digest ON events(correlation_request_key_digest,event_type,sequence)
/
