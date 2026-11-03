-- Exact current provider revision, including forward-recovery admissions.
CREATE INDEX core_current_admission_idx ON events(sequence DESC)
WHERE event_type = 'kernel.storage.provider_admitted.v1'
   OR (event_type = 'kernel.storage.history_transitioned.v1'
       AND json_type(payload_json, '$.recovery') IS NOT NULL);
