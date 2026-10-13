-- Private resource authority is projected from one canonical ternary relation.
CREATE TABLE resource_ownerships (
    resource_id TEXT NOT NULL PRIMARY KEY REFERENCES branes(id),
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    ownership_relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id),
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    CHECK (resource_id <> principal_id AND resource_id <> private_space_id),
    CHECK (principal_id <> private_space_id)
);

CREATE INDEX resource_ownerships_scope_idx
ON resource_ownerships (principal_id, private_space_id, resource_id);
