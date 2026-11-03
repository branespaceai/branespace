-- Index only canonical event coordinates; the event remains authoritative.
ALTER TABLE events ADD storage_effective_admission BIGINT GENERATED ALWAYS AS (CASE WHEN event_type='kernel.storage.provider_admitted.v1' OR (event_type='kernel.storage.history_transitioned.v1' AND JSON_CONTAINS_PATH(payload_json,'one','$.recovery')) THEN 1 ELSE 0 END) STORED
/
CREATE INDEX core_effective_admission_idx ON events (storage_effective_admission,sequence)
/
CREATE INDEX core_preparation_type_idx ON events (event_type,sequence)
/
