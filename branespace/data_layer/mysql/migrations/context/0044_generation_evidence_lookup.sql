-- Locate every operation carrying a generation identity; canonical validation remains complete.
ALTER TABLE events ADD COLUMN correlation_generation_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.generation_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.generation_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_generation_id ON events(correlation_generation_id,event_type,sequence)
/
