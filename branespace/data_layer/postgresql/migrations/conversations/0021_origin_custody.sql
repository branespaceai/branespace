-- Origin-owned custody, not a writable mirror of the remote operation ledger.
CREATE TABLE origin_attempt_custody (
    custody_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    context_id TEXT COLLATE "C" NOT NULL REFERENCES local_managed_contexts(context_id),
    local_principal_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    store_id TEXT COLLATE "C" NOT NULL,
    history_id TEXT COLLATE "C" NOT NULL,
    node_id TEXT COLLATE "C" NOT NULL,
    operation_id TEXT COLLATE "C" NOT NULL,
    attempt_id TEXT COLLATE "C" NOT NULL,
    custody_state TEXT COLLATE "C" NOT NULL CHECK (custody_state IN ('unresolved', 'settled', 'disposed')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object'),
    prepared_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    UNIQUE (store_id, history_id, node_id, operation_id, attempt_id)
);
CREATE INDEX origin_custody_event_lookup ON events
    (event_type, ((payload_json::jsonb->>'custody_id') COLLATE "C"), sequence);
CREATE INDEX origin_custody_preparation_lookup ON events
    (event_type, ((payload_json::jsonb#>>'{preparation,binding,operation_id}') COLLATE "C"),
     ((payload_json::jsonb#>>'{preparation,binding,attempt_id}') COLLATE "C"));
