-- Keep every source claiming an attempt identity visible to lifecycle validation.
CREATE INDEX pending_route_fact_identity
ON events(event_type, json_extract(payload_json, '$.attempt_id'), sequence);
