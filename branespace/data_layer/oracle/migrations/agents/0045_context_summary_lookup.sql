-- Candidate locator only. Full typed operation comparison and canonical
-- summary, source and ownership validation remain mandatory on reuse.
CREATE INDEX events_context_summary_identity ON events (
    CASE WHEN event_type='kernel.context.unit.recorded'
    AND (payload_json IS NOT JSON WITH UNIQUE KEYS OR
    NOT JSON_EXISTS(payload_json, '$?(@.summary_id.type() == "null")'))
    THEN CASE WHEN payload_json IS JSON WITH UNIQUE KEYS
    THEN COALESCE(JSON_VALUE(payload_json, '$.operation_id.stringOnly()'
    RETURNING VARCHAR2(512) NULL ON ERROR), '?') ELSE '?' END END
);
