-- Candidate locator only. Complete typed equality and canonical replay remain.
-- Ambiguous, non-scalar and oversized identities stay in the fallback bucket.
CREATE INDEX events_catalog_operation_identity ON events (
    CASE WHEN event_type IN (
    'kernel.agent_tool.catalog.reserved', 'kernel.agent_tool.catalog.dispatch_started',
    'kernel.agent_tool.catalog.observed', 'kernel.agent_tool.catalog.rejected')
    THEN CASE WHEN payload_json IS JSON WITH UNIQUE KEYS
    THEN COALESCE(JSON_VALUE(payload_json, '$.operation_id.stringOnly()'
    RETURNING VARCHAR2(36) NULL ON ERROR), '?') ELSE '?' END END
)
/
