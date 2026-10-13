-- Origin-local selection and enrollment custody. Remote authority remains remote.
CREATE TABLE local_managed_contexts (
    context_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    ownership_relation_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES relations(id),
    local_principal_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    configuration_digest TEXT COLLATE "C" NOT NULL CHECK (length(configuration_digest) = 64),
    service_origin TEXT COLLATE "C" NOT NULL,
    store_id TEXT COLLATE "C" NOT NULL,
    history_id TEXT COLLATE "C" NOT NULL,
    remote_context_id TEXT COLLATE "C" NOT NULL,
    issuer TEXT COLLATE "C" NOT NULL,
    discovery_url TEXT COLLATE "C" NOT NULL,
    client_id TEXT COLLATE "C" NOT NULL,
    redirect_uri TEXT COLLATE "C" NOT NULL,
    signing_algorithm TEXT COLLATE "C" NOT NULL,
    resource TEXT COLLATE "C" NOT NULL,
    issuer_ca_file TEXT COLLATE "C",
    service_ca_file TEXT COLLATE "C",
    remote_principal_id TEXT COLLATE "C" NOT NULL,
    remote_private_space_id TEXT COLLATE "C" NOT NULL,
    state TEXT COLLATE "C" NOT NULL CHECK (state IN ('active', 'left')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    joined_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    UNIQUE (local_principal_id, configuration_digest, remote_principal_id, remote_private_space_id)
);

CREATE TABLE local_node_bindings (
    binding_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    context_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES local_managed_contexts(context_id),
    local_principal_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    credential_id TEXT COLLATE "C" NOT NULL UNIQUE,
    revision BIGINT NOT NULL CHECK (revision >= 1),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object'),
    prepared_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id)
);

CREATE INDEX local_managed_context_event_lookup ON events
    (event_type, ((payload_json::jsonb->>'context_id') COLLATE "C"), sequence);
CREATE INDEX local_managed_context_exact_join_lookup ON events
    (event_type, ((payload_json::jsonb->>'local_principal_id') COLLATE "C"),
     ((payload_json::jsonb->>'remote_principal_id') COLLATE "C"));
CREATE INDEX local_node_event_lookup ON events
    (event_type, ((payload_json::jsonb->>'binding_id') COLLATE "C"), sequence);
