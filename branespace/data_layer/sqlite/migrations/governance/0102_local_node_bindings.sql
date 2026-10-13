CREATE TABLE local_node_bindings (
    binding_id TEXT PRIMARY KEY REFERENCES branes(id),
    context_id TEXT NOT NULL UNIQUE REFERENCES local_managed_contexts(context_id),
    local_principal_id TEXT NOT NULL REFERENCES branes(id),
    credential_id TEXT NOT NULL UNIQUE,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    prepared_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT NOT NULL REFERENCES events(id)
);

CREATE INDEX local_node_event_lookup
    ON events (event_type, json_extract(payload_json, '$.binding_id'), sequence);
CREATE INDEX local_node_context_lookup
    ON events (event_type, json_extract(payload_json, '$.context_id'));
