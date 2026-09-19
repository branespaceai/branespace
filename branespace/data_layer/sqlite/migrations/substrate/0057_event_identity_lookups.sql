-- Correlated history reads keep every matching event, regardless of event type.
-- Exclude absent identities so unrelated ledger entries do not occupy each index.
CREATE INDEX events_job_identity_idx
    ON events (json_extract(payload_json, '$.job_id'))
    WHERE json_extract(payload_json, '$.job_id') IS NOT NULL;

CREATE INDEX events_run_identity_idx
    ON events (json_extract(payload_json, '$.run_id'))
    WHERE json_extract(payload_json, '$.run_id') IS NOT NULL;

CREATE INDEX events_authorization_identity_idx
    ON events (json_extract(payload_json, '$.authorization_id'))
    WHERE json_extract(payload_json, '$.authorization_id') IS NOT NULL;

CREATE INDEX events_operation_authorization_identity_idx
    ON events (json_extract(payload_json, '$.operation_record.authorization_id'))
    WHERE json_extract(payload_json, '$.operation_record.authorization_id') IS NOT NULL;
