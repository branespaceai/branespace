-- Queue candidates and complete identity histories use bounded indexed seeks.
ALTER TABLE events ADD COLUMN correlation_session_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.session_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_session_id ON events(correlation_session_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_input_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.input_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_input_id ON events(correlation_input_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_attempt_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.attempt_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_attempt_id ON events(correlation_attempt_id,event_type,sequence)
/
