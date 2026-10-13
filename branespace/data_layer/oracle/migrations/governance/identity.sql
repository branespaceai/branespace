-- Canonical identity/history projections; this is not a complete startup schema.
CREATE TABLE core_storage_identity (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    store_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    history_id VARCHAR2(36 CHAR) NOT NULL UNIQUE,
    initialization_id VARCHAR2(36 CHAR) NOT NULL UNIQUE,
    bootstrap_digest VARCHAR2(64 BYTE) NOT NULL,
    source_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id)
)
/
CREATE TRIGGER core_identity_append_only BEFORE UPDATE OR DELETE ON core_storage_identity
BEGIN
    RAISE_APPLICATION_ERROR(-20004, 'Core identity is immutable');
END;
/
CREATE TABLE core_storage_history_receipts (
    receipt_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES branes(id),
    kind VARCHAR2(7 BYTE) NOT NULL CHECK (kind IN ('anchor', 'history')),
    source_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    payload_digest VARCHAR2(64 BYTE) NOT NULL
)
/
CREATE TRIGGER core_history_append_only BEFORE UPDATE OR DELETE ON core_storage_history_receipts
BEGIN
    RAISE_APPLICATION_ERROR(-20005, 'Core history receipts are immutable');
END;
/
CREATE TABLE core_history_deletion_exclusions (
    history_id VARCHAR2(36 CHAR) NOT NULL REFERENCES branes(id),
    conversation_id VARCHAR2(36 CHAR) NOT NULL,
    source_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    payload_digest VARCHAR2(64 BYTE) NOT NULL,
    PRIMARY KEY (history_id, conversation_id)
)
/
CREATE TRIGGER core_exclusions_append_only BEFORE UPDATE OR DELETE ON core_history_deletion_exclusions
BEGIN
    RAISE_APPLICATION_ERROR(-20006, 'Core deletion exclusions are immutable');
END;
/
CREATE TABLE local_identity_bindings (
    local_binding VARCHAR2(19 BYTE) PRIMARY KEY CHECK (local_binding='local.node.operator'),
    principal_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    private_space_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    ownership_relation_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES relations(id),
    source_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    CHECK (principal_id <> private_space_id)
)
/
CREATE TABLE resource_ownerships (
    resource_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES branes(id),
    principal_id VARCHAR2(36 CHAR) NOT NULL REFERENCES branes(id),
    private_space_id VARCHAR2(36 CHAR) NOT NULL REFERENCES branes(id),
    ownership_relation_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES relations(id),
    source_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    CHECK (resource_id <> principal_id AND resource_id <> private_space_id),
    CHECK (principal_id <> private_space_id)
)
/
CREATE INDEX resource_ownerships_scope_idx
    ON resource_ownerships(principal_id, private_space_id, resource_id)
/
CREATE TABLE managed_memberships (
    context_id VARCHAR2(255 CHAR) NOT NULL,
    principal_id VARCHAR2(36 CHAR) NOT NULL REFERENCES branes(id),
    private_space_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    ownership_relation_id VARCHAR2(36 CHAR) NOT NULL REFERENCES relations(id),
    binding_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    state VARCHAR2(7 BYTE) NOT NULL CHECK (state IN ('active','revoked')),
    revision NUMBER(19) NOT NULL CHECK (revision >= 1),
    source_event_id VARCHAR2(36 CHAR) NOT NULL REFERENCES events(id),
    PRIMARY KEY (context_id, principal_id),
    CHECK (principal_id <> private_space_id)
)
/
CREATE TABLE managed_identity_bindings (
    binding_key RAW(32) PRIMARY KEY,
    context_id VARCHAR2(255 CHAR) NOT NULL,
    issuer CLOB NOT NULL,
    subject VARCHAR2(255 CHAR) NOT NULL,
    principal_id VARCHAR2(36 CHAR) NOT NULL,
    source_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    FOREIGN KEY (context_id, principal_id) REFERENCES managed_memberships(context_id, principal_id)
)
/
