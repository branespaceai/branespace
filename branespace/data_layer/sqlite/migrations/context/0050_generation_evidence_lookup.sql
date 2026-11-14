-- Locate every operation carrying a generation identity; canonical validation remains complete.
CREATE INDEX events_correlation_generation_id ON events(json_extract(payload_json,'$.generation_id'),event_type,sequence) WHERE json_type(payload_json,'$.generation_id')='text';
