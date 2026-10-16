-- Event-derived executor identity. Raw bearer values never enter these tables.
CREATE TABLE enrolled_nodes (
    node_id TEXT PRIMARY KEY REFERENCES branes(id),
    ownership_relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id),
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    context_id TEXT COLLATE BINARY NOT NULL,
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    credential_id TEXT NOT NULL UNIQUE,
    verifier_digest TEXT NOT NULL CHECK (length(verifier_digest) = 64),
    state TEXT NOT NULL CHECK (state IN ('active', 'revoked')),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    enrollment_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    FOREIGN KEY (context_id, principal_id) REFERENCES managed_memberships(context_id, principal_id)
);

-- Includes retired revisions to prevent cross-purpose or cross-attempt reuse.
CREATE TABLE enrolled_node_credentials (
    credential_id TEXT PRIMARY KEY,
    verifier_digest TEXT NOT NULL UNIQUE CHECK (length(verifier_digest) = 64),
    node_id TEXT NOT NULL REFERENCES branes(id),
    purpose TEXT NOT NULL CHECK (purpose IN ('new_work', 'prior_attempt_evidence')),
    source_event_id TEXT NOT NULL REFERENCES events(id)
);

CREATE TABLE prior_attempt_authorities (
    authority_id TEXT PRIMARY KEY REFERENCES branes(id),
    node_relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id),
    node_id TEXT NOT NULL REFERENCES enrolled_nodes(node_id),
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    context_id TEXT COLLATE BINARY NOT NULL,
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    operation_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    origin_generation TEXT NOT NULL,
    evidence_contract TEXT COLLATE BINARY NOT NULL,
    credential_id TEXT NOT NULL UNIQUE,
    verifier_digest TEXT NOT NULL CHECK (length(verifier_digest) = 64),
    intake_state TEXT NOT NULL CHECK (intake_state IN ('active', 'revoked')),
    custody_state TEXT NOT NULL CHECK (custody_state IN ('unresolved', 'settled', 'disposed')),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    retained_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    UNIQUE (store_id, history_id, node_id, operation_id, attempt_id)
);

CREATE INDEX enrolled_node_event_lookup
    ON events (event_type, json_extract(payload_json, '$.node_id'), sequence);
CREATE INDEX prior_attempt_authority_event_lookup
    ON events (event_type, json_extract(payload_json, '$.authority_id'), sequence);
