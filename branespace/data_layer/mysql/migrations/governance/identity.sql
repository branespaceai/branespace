-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE core_storage_identity (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    store_id VARCHAR(36) NOT NULL UNIQUE,
    history_id VARCHAR(36) NOT NULL UNIQUE,
    initialization_id VARCHAR(36) NOT NULL UNIQUE,
    bootstrap_digest VARCHAR(64) NOT NULL,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    FOREIGN KEY (store_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER core_identity_append_only_upd BEFORE UPDATE ON core_storage_identity FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20004,MESSAGE_TEXT='Core identity is immutable';
END
/
CREATE TRIGGER core_identity_append_only_del BEFORE DELETE ON core_storage_identity FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20004,MESSAGE_TEXT='Core identity is immutable';
END
/
CREATE TABLE core_storage_history_receipts (
    receipt_id VARCHAR(36) PRIMARY KEY,
    kind VARCHAR(7) NOT NULL CHECK (kind IN ('anchor', 'history')),
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    payload_digest VARCHAR(64) NOT NULL,
    FOREIGN KEY (receipt_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER core_history_append_only_upd BEFORE UPDATE ON core_storage_history_receipts FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20005,MESSAGE_TEXT='Core history receipts are immutable';
END
/
CREATE TRIGGER core_history_append_only_del BEFORE DELETE ON core_storage_history_receipts FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20005,MESSAGE_TEXT='Core history receipts are immutable';
END
/
CREATE TABLE core_history_deletion_exclusions (
    history_id VARCHAR(36) NOT NULL,
    conversation_id VARCHAR(36) NOT NULL,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    payload_digest VARCHAR(64) NOT NULL,
    PRIMARY KEY (history_id, conversation_id),
    FOREIGN KEY (history_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER core_exclusions_append_only_upd BEFORE UPDATE ON core_history_deletion_exclusions FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20006,MESSAGE_TEXT='Core deletion exclusions are immutable';
END
/
CREATE TRIGGER core_exclusions_append_only_del BEFORE DELETE ON core_history_deletion_exclusions FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20006,MESSAGE_TEXT='Core deletion exclusions are immutable';
END
/
CREATE TABLE local_identity_bindings (
    local_binding VARCHAR(19) PRIMARY KEY CHECK (local_binding='local.node.operator'),
    principal_id VARCHAR(36) NOT NULL UNIQUE,
    private_space_id VARCHAR(36) NOT NULL UNIQUE,
    ownership_relation_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    CHECK (principal_id <> private_space_id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE resource_ownerships (
    resource_id VARCHAR(36) PRIMARY KEY,
    principal_id VARCHAR(36) NOT NULL,
    private_space_id VARCHAR(36) NOT NULL,
    ownership_relation_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    CHECK (resource_id <> principal_id AND resource_id <> private_space_id),
    CHECK (principal_id <> private_space_id),
    FOREIGN KEY (resource_id) REFERENCES branes(id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX resource_ownerships_scope_idx
    ON resource_ownerships(principal_id, private_space_id, resource_id)
/
CREATE TABLE managed_memberships (
    context_id VARCHAR(255) NOT NULL,
    principal_id VARCHAR(36) NOT NULL,
    private_space_id VARCHAR(36) NOT NULL UNIQUE,
    ownership_relation_id VARCHAR(36) NOT NULL,
    binding_event_id VARCHAR(36) NOT NULL UNIQUE,
    state VARCHAR(7) NOT NULL CHECK (state IN ('active','revoked')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    source_event_id VARCHAR(36) NOT NULL,
    PRIMARY KEY (context_id, principal_id),
    CHECK (principal_id <> private_space_id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (binding_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE managed_identity_bindings (
    binding_key BINARY(32) PRIMARY KEY,
    context_id VARCHAR(255) NOT NULL,
    issuer LONGTEXT NOT NULL,
    subject VARCHAR(255) NOT NULL,
    principal_id VARCHAR(36) NOT NULL,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    FOREIGN KEY (context_id, principal_id) REFERENCES managed_memberships(context_id, principal_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
