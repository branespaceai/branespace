CREATE TABLE core_storage_identity (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    store_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    initialization_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    bootstrap_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (store_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(store_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX core_storage_identity_u1 ON core_storage_identity(store_id)
/
CREATE UNIQUE INDEX core_storage_identity_u2 ON core_storage_identity(history_id)
/
CREATE UNIQUE INDEX core_storage_identity_u3 ON core_storage_identity(initialization_id)
/
CREATE UNIQUE INDEX core_storage_identity_u4 ON core_storage_identity(source_event_id)
/
CREATE TABLE core_storage_history_receipts (
    receipt_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    kind nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (kind IN ('anchor', 'history')),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    payload_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (receipt_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(receipt_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX core_storage_history_receipts_u1 ON core_storage_history_receipts(source_event_id)
/
CREATE TABLE core_history_deletion_exclusions (
    history_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    conversation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    payload_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED (history_id, conversation_id),
    FOREIGN KEY (history_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(history_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX core_history_deletion_exclusions_u1 ON core_history_deletion_exclusions(source_event_id)
/
CREATE TABLE local_identity_bindings (
    local_binding nvarchar(19) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (local_binding='local.node.operator'),
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    ownership_relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK (principal_id <> private_space_id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(ownership_relation_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX local_identity_bindings_u1 ON local_identity_bindings(principal_id)
/
CREATE UNIQUE INDEX local_identity_bindings_u2 ON local_identity_bindings(private_space_id)
/
CREATE UNIQUE INDEX local_identity_bindings_u3 ON local_identity_bindings(ownership_relation_id)
/
CREATE UNIQUE INDEX local_identity_bindings_u4 ON local_identity_bindings(source_event_id)
/
CREATE TABLE resource_ownerships (
    resource_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    ownership_relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK (resource_id <> principal_id AND resource_id <> private_space_id),
    CHECK (principal_id <> private_space_id),
    FOREIGN KEY (resource_id) REFERENCES branes(id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(resource_id)<=72),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(ownership_relation_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX resource_ownerships_u1 ON resource_ownerships(ownership_relation_id)
/
CREATE UNIQUE INDEX resource_ownerships_u2 ON resource_ownerships(source_event_id)
/
CREATE INDEX resource_ownerships_scope_idx
    ON resource_ownerships(principal_id, private_space_id, resource_id)
/
CREATE TABLE managed_memberships (
    context_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    ownership_relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    binding_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('active','revoked')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED (context_id, principal_id),
    CHECK (principal_id <> private_space_id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (binding_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(ownership_relation_id)<=72),
    CHECK (DATALENGTH(binding_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX managed_memberships_u1 ON managed_memberships(private_space_id)
/
CREATE UNIQUE INDEX managed_memberships_u2 ON managed_memberships(binding_event_id)
/
CREATE TABLE managed_identity_bindings (
    binding_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    context_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    issuer nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    subject nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (context_id, principal_id) REFERENCES managed_memberships(context_id, principal_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX managed_identity_bindings_u1 ON managed_identity_bindings(source_event_id)
/
