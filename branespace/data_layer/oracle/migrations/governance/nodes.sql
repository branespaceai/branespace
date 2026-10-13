-- Event-derived local selection and remote executor custody. No raw credentials.
CREATE TABLE local_managed_contexts (
    context_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    ownership_relation_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES relations(id),
    local_principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    configuration_digest VARCHAR2(64 BYTE) NOT NULL CHECK (LENGTH(configuration_digest)=64),
    configuration_json CLOB NOT NULL CHECK (configuration_json IS JSON STRICT),
    remote_principal_id VARCHAR2(36 BYTE) NOT NULL,
    remote_private_space_id VARCHAR2(36 BYTE) NOT NULL,
    state VARCHAR2(6 BYTE) NOT NULL CHECK (state IN ('active','left')),
    revision NUMBER(19) NOT NULL CHECK (revision>=1),
    joined_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    source_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    UNIQUE (local_principal_id,configuration_digest,remote_principal_id,remote_private_space_id)
)
/
CREATE TABLE local_node_bindings (
    binding_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    context_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES local_managed_contexts(context_id),
    local_principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    credential_id VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    revision NUMBER(19) NOT NULL CHECK (revision>=1),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT),
    prepared_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    source_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id)
)
/
CREATE TABLE enrolled_nodes (
    node_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    ownership_relation_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES relations(id),
    store_id VARCHAR2(36 BYTE) NOT NULL,
    history_id VARCHAR2(36 BYTE) NOT NULL,
    context_id VARCHAR2(255 CHAR) NOT NULL,
    principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    private_space_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    credential_id VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    verifier_digest VARCHAR2(64 BYTE) NOT NULL CHECK (LENGTH(verifier_digest)=64),
    state VARCHAR2(7 BYTE) NOT NULL CHECK (state IN ('active','revoked')),
    revision NUMBER(19) NOT NULL CHECK (revision>=1),
    enrollment_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    source_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    FOREIGN KEY (context_id,principal_id) REFERENCES managed_memberships(context_id,principal_id)
)
/
CREATE TABLE enrolled_node_credentials (
    credential_id VARCHAR2(36 BYTE) PRIMARY KEY,
    verifier_digest VARCHAR2(64 BYTE) NOT NULL UNIQUE CHECK (LENGTH(verifier_digest)=64),
    node_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    purpose VARCHAR2(22 BYTE) NOT NULL CHECK (purpose IN ('new_work','prior_attempt_evidence')),
    source_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id)
)
/
CREATE TABLE prior_attempt_authorities (
    authority_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    node_relation_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES relations(id),
    node_id VARCHAR2(36 BYTE) NOT NULL REFERENCES enrolled_nodes(node_id),
    store_id VARCHAR2(36 BYTE) NOT NULL,
    history_id VARCHAR2(36 BYTE) NOT NULL,
    context_id VARCHAR2(255 CHAR) NOT NULL,
    principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    private_space_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    operation_id VARCHAR2(36 BYTE) NOT NULL,
    attempt_id VARCHAR2(36 BYTE) NOT NULL,
    origin_generation VARCHAR2(36 BYTE) NOT NULL,
    evidence_contract VARCHAR2(255 CHAR) NOT NULL,
    credential_id VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    verifier_digest VARCHAR2(64 BYTE) NOT NULL CHECK (LENGTH(verifier_digest)=64),
    intake_state VARCHAR2(7 BYTE) NOT NULL CHECK (intake_state IN ('active','revoked')),
    custody_state VARCHAR2(10 BYTE) NOT NULL CHECK (custody_state IN ('unresolved','settled','disposed')),
    revision NUMBER(19) NOT NULL CHECK (revision>=1),
    retained_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    source_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    UNIQUE (store_id,history_id,node_id,operation_id,attempt_id)
)
/
