-- Locate every operation carrying a generation identity; canonical validation remains complete.
CREATE INDEX events_correlation_generation_id ON events(((payload_json::jsonb->>'generation_id') COLLATE "C"),event_type,sequence) WHERE jsonb_typeof(payload_json::jsonb->'generation_id')='string';
