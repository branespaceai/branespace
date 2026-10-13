-- Local transport attribution resolves to one durable, offline principal.
-- This projection grants no managed-resource or capability authority.
CREATE TABLE local_identity_bindings (
    local_binding TEXT PRIMARY KEY NOT NULL CHECK (local_binding = 'local.node.operator'),
    principal_id TEXT NOT NULL UNIQUE REFERENCES branes(id),
    private_space_id TEXT NOT NULL UNIQUE REFERENCES branes(id),
    ownership_relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id),
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    CHECK (principal_id <> private_space_id)
);
