-- Locate every operation carrying a generation identity; canonical validation remains complete.
CREATE INDEX events_correlation_generation_id ON events(CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN JSON_EXISTS(payload_json, '$?(@.generation_id.type() == "string")') THEN COALESCE(JSON_VALUE(payload_json, '$.generation_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END,event_type,sequence)
/
