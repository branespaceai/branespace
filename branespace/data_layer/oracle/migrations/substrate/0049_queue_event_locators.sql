-- Queue candidates and complete identity histories use bounded indexed seeks.
CREATE INDEX events_correlation_session_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.session_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.session_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/

CREATE INDEX events_correlation_input_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.input_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.input_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/

CREATE INDEX events_correlation_attempt_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.attempt_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.attempt_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/
