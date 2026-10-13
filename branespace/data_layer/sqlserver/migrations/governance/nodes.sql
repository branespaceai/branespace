CREATE TABLE local_managed_contexts (
    context_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    ownership_relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    local_principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    configuration_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((configuration_digest)+N'#')-1)=64),
    configuration_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(configuration_json,VALUE)=1),
    remote_principal_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    remote_private_space_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(6) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('active','left')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    joined_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (context_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (local_principal_id) REFERENCES branes(id),
    FOREIGN KEY (joined_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(context_id)<=72),
    CHECK (DATALENGTH(ownership_relation_id)<=72),
    CHECK (DATALENGTH(local_principal_id)<=72),
    CHECK (DATALENGTH(joined_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX local_managed_contexts_u1 ON local_managed_contexts(ownership_relation_id)
/
CREATE UNIQUE INDEX local_managed_contexts_u2 ON local_managed_contexts(joined_event_id)
/
CREATE UNIQUE INDEX local_managed_contexts_u3 ON local_managed_contexts(local_principal_id,configuration_digest,remote_principal_id,remote_private_space_id)
/
CREATE TABLE local_node_bindings (
    binding_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    context_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    local_principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    credential_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>=1),
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    prepared_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (binding_id) REFERENCES branes(id),
    FOREIGN KEY (context_id) REFERENCES local_managed_contexts(context_id),
    FOREIGN KEY (local_principal_id) REFERENCES branes(id),
    FOREIGN KEY (prepared_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(binding_id)<=72),
    CHECK (DATALENGTH(context_id)<=72),
    CHECK (DATALENGTH(local_principal_id)<=72),
    CHECK (DATALENGTH(prepared_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX local_node_bindings_u1 ON local_node_bindings(context_id)
/
CREATE UNIQUE INDEX local_node_bindings_u2 ON local_node_bindings(credential_id)
/
CREATE UNIQUE INDEX local_node_bindings_u3 ON local_node_bindings(prepared_event_id)
/
CREATE TABLE enrolled_nodes (
    node_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    ownership_relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    store_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    context_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    credential_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    verifier_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((verifier_digest)+N'#')-1)=64),
    state nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('active','revoked')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    enrollment_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (context_id,principal_id) REFERENCES managed_memberships(context_id,principal_id),
    FOREIGN KEY (node_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (enrollment_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(node_id)<=72),
    CHECK (DATALENGTH(ownership_relation_id)<=72),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(enrollment_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX enrolled_nodes_u1 ON enrolled_nodes(ownership_relation_id)
/
CREATE UNIQUE INDEX enrolled_nodes_u2 ON enrolled_nodes(credential_id)
/
CREATE UNIQUE INDEX enrolled_nodes_u3 ON enrolled_nodes(enrollment_event_id)
/
CREATE TABLE enrolled_node_credentials (
    credential_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    verifier_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((verifier_digest)+N'#')-1)=64),
    node_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    purpose nvarchar(22) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (purpose IN ('new_work','prior_attempt_evidence')),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (node_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(node_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX enrolled_node_credentials_u1 ON enrolled_node_credentials(verifier_digest)
/
CREATE TABLE prior_attempt_authorities (
    authority_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    node_relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    node_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    store_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    context_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    attempt_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    origin_generation nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    evidence_contract nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    credential_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    verifier_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((verifier_digest)+N'#')-1)=64),
    intake_state nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (intake_state IN ('active','revoked')),
    custody_state nvarchar(10) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (custody_state IN ('unresolved','settled','disposed')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    retained_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (authority_id) REFERENCES branes(id),
    FOREIGN KEY (node_relation_id) REFERENCES relations(id),
    FOREIGN KEY (node_id) REFERENCES enrolled_nodes(node_id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (retained_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(authority_id)<=72),
    CHECK (DATALENGTH(node_relation_id)<=72),
    CHECK (DATALENGTH(node_id)<=72),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(retained_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX prior_attempt_authorities_u1 ON prior_attempt_authorities(node_relation_id)
/
CREATE UNIQUE INDEX prior_attempt_authorities_u2 ON prior_attempt_authorities(credential_id)
/
CREATE UNIQUE INDEX prior_attempt_authorities_u3 ON prior_attempt_authorities(retained_event_id)
/
CREATE UNIQUE INDEX prior_attempt_authorities_u4 ON prior_attempt_authorities(store_id,history_id,node_id,operation_id,attempt_id)
/
