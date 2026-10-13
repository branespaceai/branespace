-- Canonical operation custody only; query content, relevance claims and ranking
-- are not retained. Historical mutable rows are not inferred into durable facts.
CREATE INDEX events_relevance_query_history_idx
ON events (json_extract(payload_json, '$.operation_id'), sequence)
WHERE (event_type = 'kernel.relevance.query_operation.recorded'
       OR source = 'kernel.relevance.query');
