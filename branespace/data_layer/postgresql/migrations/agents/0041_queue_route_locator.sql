-- Keep every source claiming an attempt identity visible to lifecycle validation.
CREATE INDEX pending_route_fact_identity
ON events(event_type, ((payload_json::jsonb->>'attempt_id') COLLATE "C"), sequence);
