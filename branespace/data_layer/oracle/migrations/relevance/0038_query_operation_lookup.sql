-- Accelerate exact query-history reads without replacing canonical validation.
-- Keep malformed/ambiguous identities in a searchable fallback bucket.
CREATE INDEX events_relevance_query_identity ON events (
    CASE WHEN event_type='kernel.relevance.query_operation.recorded'
    OR source='kernel.relevance.query' THEN CASE WHEN payload_json IS JSON WITH UNIQUE KEYS
    THEN COALESCE(JSON_VALUE(payload_json, '$.operation_id.stringOnly()'
    RETURNING VARCHAR2(36) NULL ON ERROR), '?') ELSE '?' END END
)
/
