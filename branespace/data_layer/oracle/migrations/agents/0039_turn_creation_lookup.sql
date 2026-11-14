-- Creation candidates only; full typed matching and graph validation remain.
-- Ambiguous and oversized keys remain in the searchable fallback bucket.
CREATE INDEX events_brane_creation_identity ON events (
    CASE WHEN event_type='kernel.brane.created' THEN
    CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN
    COALESCE(JSON_VALUE(payload_json, '$.brane_id.stringOnly()'
    RETURNING VARCHAR2(512) NULL ON ERROR), '?') ELSE '?' END END
)
/
CREATE INDEX events_relation_creation_identity ON events (
    CASE WHEN event_type='kernel.relation.created' THEN
    CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN
    COALESCE(JSON_VALUE(payload_json, '$.relation_id.stringOnly()'
    RETURNING VARCHAR2(512) NULL ON ERROR), '?') ELSE '?' END END
)
/
