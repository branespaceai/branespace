-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE local_managed_contexts (
    context_id VARCHAR(36) PRIMARY KEY,
    ownership_relation_id VARCHAR(36) NOT NULL UNIQUE,
    local_principal_id VARCHAR(36) NOT NULL,
    configuration_digest VARCHAR(64) NOT NULL CHECK (CHAR_LENGTH(configuration_digest)=64),
    configuration_json LONGTEXT NOT NULL CHECK (JSON_VALID(configuration_json)=1),
    remote_principal_id VARCHAR(36) NOT NULL,
    remote_private_space_id VARCHAR(36) NOT NULL,
    state VARCHAR(6) NOT NULL CHECK (state IN ('active','left')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    joined_event_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL,
    UNIQUE (local_principal_id,configuration_digest,remote_principal_id,remote_private_space_id),
    FOREIGN KEY (context_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (local_principal_id) REFERENCES branes(id),
    FOREIGN KEY (joined_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE local_node_bindings (
    binding_id VARCHAR(36) PRIMARY KEY,
    context_id VARCHAR(36) NOT NULL UNIQUE,
    local_principal_id VARCHAR(36) NOT NULL,
    credential_id VARCHAR(36) NOT NULL UNIQUE,
    revision BIGINT NOT NULL CHECK (revision>=1),
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    prepared_event_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL,
    FOREIGN KEY (binding_id) REFERENCES branes(id),
    FOREIGN KEY (context_id) REFERENCES local_managed_contexts(context_id),
    FOREIGN KEY (local_principal_id) REFERENCES branes(id),
    FOREIGN KEY (prepared_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE enrolled_nodes (
    node_id VARCHAR(36) PRIMARY KEY,
    ownership_relation_id VARCHAR(36) NOT NULL UNIQUE,
    store_id VARCHAR(36) NOT NULL,
    history_id VARCHAR(36) NOT NULL,
    context_id VARCHAR(255) NOT NULL,
    principal_id VARCHAR(36) NOT NULL,
    private_space_id VARCHAR(36) NOT NULL,
    credential_id VARCHAR(36) NOT NULL UNIQUE,
    verifier_digest VARCHAR(64) NOT NULL CHECK (CHAR_LENGTH(verifier_digest)=64),
    state VARCHAR(7) NOT NULL CHECK (state IN ('active','revoked')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    enrollment_event_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL,
    FOREIGN KEY (context_id,principal_id) REFERENCES managed_memberships(context_id,principal_id),
    FOREIGN KEY (node_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (enrollment_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE enrolled_node_credentials (
    credential_id VARCHAR(36) PRIMARY KEY,
    verifier_digest VARCHAR(64) NOT NULL UNIQUE CHECK (CHAR_LENGTH(verifier_digest)=64),
    node_id VARCHAR(36) NOT NULL,
    purpose VARCHAR(22) NOT NULL CHECK (purpose IN ('new_work','prior_attempt_evidence')),
    source_event_id VARCHAR(36) NOT NULL,
    FOREIGN KEY (node_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE prior_attempt_authorities (
    authority_id VARCHAR(36) PRIMARY KEY,
    node_relation_id VARCHAR(36) NOT NULL UNIQUE,
    node_id VARCHAR(36) NOT NULL,
    store_id VARCHAR(36) NOT NULL,
    history_id VARCHAR(36) NOT NULL,
    context_id VARCHAR(255) NOT NULL,
    principal_id VARCHAR(36) NOT NULL,
    private_space_id VARCHAR(36) NOT NULL,
    operation_id VARCHAR(36) NOT NULL,
    attempt_id VARCHAR(36) NOT NULL,
    origin_generation VARCHAR(36) NOT NULL,
    evidence_contract VARCHAR(255) NOT NULL,
    credential_id VARCHAR(36) NOT NULL UNIQUE,
    verifier_digest VARCHAR(64) NOT NULL CHECK (CHAR_LENGTH(verifier_digest)=64),
    intake_state VARCHAR(7) NOT NULL CHECK (intake_state IN ('active','revoked')),
    custody_state VARCHAR(10) NOT NULL CHECK (custody_state IN ('unresolved','settled','disposed')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    retained_event_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL,
    UNIQUE (store_id,history_id,node_id,operation_id,attempt_id),
    FOREIGN KEY (authority_id) REFERENCES branes(id),
    FOREIGN KEY (node_relation_id) REFERENCES relations(id),
    FOREIGN KEY (node_id) REFERENCES enrolled_nodes(node_id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (retained_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
