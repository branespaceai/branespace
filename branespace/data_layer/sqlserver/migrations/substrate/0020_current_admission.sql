-- Index only canonical event coordinates; the event remains authoritative.
ALTER TABLE events ADD storage_effective_admission AS (CASE WHEN event_type='kernel.storage.provider_admitted.v1' OR (event_type='kernel.storage.history_transitioned.v1' AND JSON_PATH_EXISTS(payload_json,'$.recovery')=1) THEN CONVERT(bigint,1) ELSE CONVERT(bigint,0) END) PERSISTED
/
CREATE INDEX core_effective_admission_idx ON events (storage_effective_admission,sequence)
/
CREATE INDEX core_preparation_type_idx ON events (event_type,sequence)
/
