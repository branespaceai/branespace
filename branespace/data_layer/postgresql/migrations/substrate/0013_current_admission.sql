-- Exact current provider evidence, without scanning superseded admissions.
CREATE INDEX core_effective_admission_idx ON events (sequence DESC)
WHERE event_type = 'kernel.storage.provider_admitted.v1'
   OR (event_type = 'kernel.storage.history_transitioned.v1'
       AND payload_json::jsonb ? 'recovery');
CREATE INDEX core_preparation_source_idx ON events (source, sequence);
