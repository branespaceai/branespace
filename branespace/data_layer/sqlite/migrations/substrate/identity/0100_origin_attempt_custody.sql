CREATE TABLE origin_attempt_custody (
    custody_id TEXT PRIMARY KEY REFERENCES branes(id),
    context_id TEXT NOT NULL REFERENCES local_managed_contexts(context_id),
    local_principal_id TEXT NOT NULL REFERENCES branes(id),
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    custody_state TEXT NOT NULL CHECK (custody_state IN ('unresolved', 'settled', 'disposed')),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    prepared_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    UNIQUE (store_id, history_id, node_id, operation_id, attempt_id)
);

CREATE INDEX origin_custody_event_lookup
    ON events (event_type, json_extract(payload_json, '$.custody_id'), sequence);
CREATE INDEX origin_custody_preparation_lookup
    ON events (event_type, json_extract(payload_json, '$.preparation.binding.operation_id'),
               json_extract(payload_json, '$.preparation.binding.attempt_id'));
CREATE INDEX origin_custody_unresolved_lookup
    ON events (event_type, json_extract(payload_json, '$.local_principal_id'),
               json_extract(payload_json, '$.custody_state'));
