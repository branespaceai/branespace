-- Local non-secret selection metadata; remote facts remain at their managed service.
CREATE TABLE local_managed_contexts (
    context_id TEXT PRIMARY KEY REFERENCES branes(id),
    ownership_relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id),
    local_principal_id TEXT NOT NULL REFERENCES branes(id),
    configuration_digest TEXT NOT NULL CHECK (length(configuration_digest) = 64),
    service_origin TEXT COLLATE BINARY NOT NULL,
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    remote_context_id TEXT COLLATE BINARY NOT NULL,
    issuer TEXT COLLATE BINARY NOT NULL,
    discovery_url TEXT COLLATE BINARY NOT NULL,
    client_id TEXT COLLATE BINARY NOT NULL,
    redirect_uri TEXT COLLATE BINARY NOT NULL,
    signing_algorithm TEXT NOT NULL,
    resource TEXT COLLATE BINARY NOT NULL,
    issuer_ca_file TEXT,
    service_ca_file TEXT,
    remote_principal_id TEXT NOT NULL,
    remote_private_space_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('active', 'left')),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    joined_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    UNIQUE (local_principal_id, configuration_digest, remote_principal_id, remote_private_space_id)
);

CREATE INDEX local_managed_context_event_lookup
    ON events (event_type, json_extract(payload_json, '$.context_id'), sequence);

CREATE INDEX local_managed_context_exact_join_lookup
    ON events (event_type, json_extract(payload_json, '$.local_principal_id'),
               json_extract(payload_json, '$.remote_principal_id'));
