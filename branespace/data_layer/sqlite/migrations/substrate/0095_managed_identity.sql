-- Exact identity binding and revocable membership remain separate projections.
CREATE TABLE managed_memberships (
    context_id TEXT COLLATE BINARY NOT NULL,
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    ownership_relation_id TEXT NOT NULL REFERENCES relations(id),
    binding_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    state TEXT NOT NULL CHECK (state IN ('active', 'revoked')),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    PRIMARY KEY (context_id, principal_id),
    UNIQUE (private_space_id),
    CHECK (principal_id <> private_space_id)
);

CREATE TABLE managed_identity_bindings (
    context_id TEXT COLLATE BINARY NOT NULL,
    issuer TEXT COLLATE BINARY NOT NULL,
    subject TEXT COLLATE BINARY NOT NULL,
    principal_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    PRIMARY KEY (context_id, issuer, subject),
    FOREIGN KEY (context_id, principal_id)
        REFERENCES managed_memberships(context_id, principal_id)
);
