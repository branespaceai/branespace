CREATE INDEX agent_tool_catalog_operation_lineage
ON events (json_extract(payload_json, '$.operation_id'), sequence)
WHERE event_type IN (
    'kernel.agent_tool.catalog.reserved',
    'kernel.agent_tool.catalog.dispatch_started',
    'kernel.agent_tool.catalog.observed',
    'kernel.agent_tool.catalog.rejected'
);
