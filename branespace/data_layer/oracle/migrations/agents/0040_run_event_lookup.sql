-- Sparse locators only. The full typed predicate and canonical decoder remain.
-- Missing/non-string keys cannot match; ambiguous and oversized strings remain
-- in the fallback bucket rather than disappearing from validation.
CREATE INDEX events_job_identity ON events (
    CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN
    CASE WHEN JSON_EXISTS(payload_json, '$?(@.job_id.type() == "string")') THEN
    COALESCE(JSON_VALUE(payload_json, '$.job_id.stringOnly()'
    RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END
)
/
CREATE INDEX events_run_identity ON events (
    CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN
    CASE WHEN JSON_EXISTS(payload_json, '$?(@.run_id.type() == "string")') THEN
    COALESCE(JSON_VALUE(payload_json, '$.run_id.stringOnly()'
    RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END
)
/
