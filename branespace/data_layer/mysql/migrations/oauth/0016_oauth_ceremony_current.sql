-- Native current ceremony coordinates; canonical protocol records remain in events.
-- An explicit migration-owner reducer completes the initially unavailable projection.
ALTER TABLE events ADD oauth_ceremony_subject_id VARCHAR(36) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN source='kernel.connection_authorizations.oauth' AND (JSON_TYPE(JSON_EXTRACT(payload_json, '$.subject_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.subject_id')))<=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.subject_id')) COLLATE utf8mb4_0900_bin) END) VIRTUAL
/
CREATE INDEX oauth_ceremony_subject_idx ON events (oauth_ceremony_subject_id,sequence)
/
ALTER TABLE events ADD oauth_ceremony_authorization_id VARCHAR(36) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN source='kernel.connection_authorizations.oauth' AND (JSON_TYPE(JSON_EXTRACT(payload_json, '$.authorization_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.authorization_id')))<=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.authorization_id')) COLLATE utf8mb4_0900_bin) END) VIRTUAL
/
CREATE INDEX oauth_ceremony_authorization_idx ON events (oauth_ceremony_authorization_id,sequence)
/
ALTER TABLE events ADD oauth_ceremony_connection_id VARCHAR(37) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN source='kernel.connection_authorizations.oauth' AND event_type='kernel.connection_authorization.oauth.operation.reserved' AND (JSON_TYPE(JSON_EXTRACT(payload_json, '$.lease_generation')) COLLATE utf8mb4_0900_bin)='INTEGER' AND JSON_EXTRACT(payload_json, '$.lease_generation')=1 AND (JSON_TYPE(JSON_EXTRACT(payload_json, '$.connection_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.connection_id')))<=37 THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.connection_id')) COLLATE utf8mb4_0900_bin) END) VIRTUAL
/
ALTER TABLE events ADD oauth_ceremony_profile_id VARCHAR(256) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN source='kernel.connection_authorizations.oauth' AND event_type='kernel.connection_authorization.oauth.operation.reserved' AND (JSON_TYPE(JSON_EXTRACT(payload_json, '$.lease_generation')) COLLATE utf8mb4_0900_bin)='INTEGER' AND JSON_EXTRACT(payload_json, '$.lease_generation')=1 AND (JSON_TYPE(JSON_EXTRACT(payload_json, '$.operation_record.authorization_profile_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.operation_record.authorization_profile_id')))<=256 THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.operation_record.authorization_profile_id')) COLLATE utf8mb4_0900_bin) END) VIRTUAL
/
CREATE INDEX oauth_ceremony_initial_idx ON events (oauth_ceremony_connection_id,oauth_ceremony_profile_id,sequence)
/
CREATE TABLE oauth_ceremony_heads (
    authorization_id VARCHAR(36) NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(authorization_id)<=36),
    connection_id VARCHAR(37) NOT NULL CHECK (CHAR_LENGTH(connection_id)<=37),
    authorization_profile_id VARCHAR(256) NOT NULL CHECK (CHAR_LENGTH(authorization_profile_id)<=256),
    initial_operation_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(initial_operation_id)<=36),
    latest_operation_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(latest_operation_id)<=36),
    binding_operation_id VARCHAR(36) CHECK (CHAR_LENGTH(binding_operation_id)<=36),
    lease_operation_id VARCHAR(36) CHECK (CHAR_LENGTH(lease_operation_id)<=36),
    lease_generation BIGINT NOT NULL CHECK (lease_generation BETWEEN 0 AND 9223372036854775807),
    lease_unresolved BIGINT NOT NULL CHECK (lease_unresolved BETWEEN 0 AND 1),
    lifecycle_state VARCHAR(15) NOT NULL CHECK (CHAR_LENGTH(lifecycle_state)<=15),
    lifecycle_revision BIGINT NOT NULL CHECK (lifecycle_revision BETWEEN 0 AND 9223372036854775807),
    lifecycle_event_id VARCHAR(36) CHECK (CHAR_LENGTH(lifecycle_event_id)<=36),
    lifecycle_binding_event_id VARCHAR(36) CHECK (CHAR_LENGTH(lifecycle_binding_event_id)<=36),
    lifecycle_operation_id VARCHAR(36) CHECK (CHAR_LENGTH(lifecycle_operation_id)<=36),
    maximum_generation BIGINT NOT NULL CHECK (maximum_generation BETWEEN 0 AND 9223372036854775807),
    maximum_generation_event_id VARCHAR(36) CHECK (CHAR_LENGTH(maximum_generation_event_id)<=36),
    current_custody_id VARCHAR(36) CHECK (CHAR_LENGTH(current_custody_id)<=36),
    binding_event_id VARCHAR(36) CHECK (CHAR_LENGTH(binding_event_id)<=36),
    binding_digest VARCHAR(71) CHECK (CHAR_LENGTH(binding_digest)<=71),
    pointer_event_id VARCHAR(36) CHECK (CHAR_LENGTH(pointer_event_id)<=36),
    binding_revision BIGINT NOT NULL CHECK (binding_revision BETWEEN 0 AND 9223372036854775807),
    pointer_revision BIGINT NOT NULL CHECK (pointer_revision BETWEEN 0 AND 9223372036854775807),
    last_event_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(last_event_id)<=36),
    current_validation_digest VARCHAR(71) CHECK (CHAR_LENGTH(current_validation_digest)<=71),
    current_disconnect_operation_id VARCHAR(36) CHECK (CHAR_LENGTH(current_disconnect_operation_id)<=36),
    complete BIGINT NOT NULL CHECK (complete BETWEEN 0 AND 1),
    CHECK (lifecycle_state IN ('absent','authorizing','ready','refreshing','action_required','disconnected','revoked','outcome_unknown')),
    FOREIGN KEY (lifecycle_event_id) REFERENCES events(id),
    FOREIGN KEY (lifecycle_binding_event_id) REFERENCES events(id),
    FOREIGN KEY (maximum_generation_event_id) REFERENCES events(id),
    FOREIGN KEY (binding_event_id) REFERENCES events(id),
    FOREIGN KEY (pointer_event_id) REFERENCES events(id),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    UNIQUE (connection_id,authorization_profile_id),
    CHECK (lease_operation_id IS NOT NULL OR lease_unresolved=0),
    CHECK (lease_generation>0 OR lease_operation_id IS NULL),
    CHECK (lifecycle_revision>0 OR lifecycle_state='absent')
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE oauth_ceremony_operations (
    operation_id VARCHAR(36) NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(operation_id)<=36),
    authorization_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    reservation_event_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(reservation_event_id)<=36),
    latest_event_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(latest_event_id)<=36),
    callback_event_id VARCHAR(36) CHECK (CHAR_LENGTH(callback_event_id)<=36),
    operation_kind VARCHAR(11) NOT NULL CHECK (CHAR_LENGTH(operation_kind)<=11),
    stage VARCHAR(18) NOT NULL CHECK (CHAR_LENGTH(stage)<=18),
    state_revision BIGINT NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    outcome VARCHAR(15) CHECK (CHAR_LENGTH(outcome)<=15),
    prior_custody_id VARCHAR(36) CHECK (CHAR_LENGTH(prior_custody_id)<=36),
    prior_pointer_event_id VARCHAR(36) CHECK (CHAR_LENGTH(prior_pointer_event_id)<=36),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    FOREIGN KEY (callback_event_id) REFERENCES events(id),
    CHECK (operation_kind IN ('authorize','reauthorize','refresh','reconcile','disconnect')),
    CHECK (stage IN ('reserved','discovery_approval','discovering','ceremony_approval','pending_callback','exchanging','refreshing','reconciling','disconnecting','settled')),
    CHECK (outcome IN ('no_effect','succeeded','action_required','outcome_unknown')),
    FOREIGN KEY (prior_pointer_event_id) REFERENCES events(id),
    CHECK ((stage='settled' AND outcome IS NOT NULL) OR (stage<>'settled' AND outcome IS NULL)),
    CHECK (stage IN ('reserved','settled') OR (operation_kind IN ('authorize','reauthorize') AND stage IN ('discovery_approval','discovering','ceremony_approval','pending_callback','exchanging')) OR (operation_kind='refresh' AND stage='refreshing') OR (operation_kind='reconcile' AND stage='reconciling') OR (operation_kind='disconnect' AND stage='disconnecting'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE oauth_ceremony_approvals (
    approval_id VARCHAR(36) NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(approval_id)<=36),
    authorization_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    operation_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(operation_id)<=36),
    preparation_event_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(preparation_event_id)<=36),
    latest_event_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(latest_event_id)<=36),
    phase VARCHAR(18) NOT NULL CHECK (CHAR_LENGTH(phase)<=18),
    state VARCHAR(11) NOT NULL CHECK (CHAR_LENGTH(state)<=11),
    state_revision BIGINT NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    selection_id VARCHAR(36) CHECK (CHAR_LENGTH(selection_id)<=36),
    registration_id VARCHAR(36) CHECK (CHAR_LENGTH(registration_id)<=36),
    FOREIGN KEY (preparation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (phase IN ('metadata_discovery','browser_ceremony')),
    CHECK (state IN ('prepared','approved','denied','consumed','expired','invalidated')),
    UNIQUE (operation_id,phase),
    CHECK ((state='prepared' AND state_revision=1) OR (state IN ('approved','denied') AND state_revision=2) OR (state='consumed' AND state_revision=3) OR (state IN ('expired','invalidated') AND state_revision IN (2,3)))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE oauth_ceremony_effects (
    effect_id VARCHAR(36) NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(effect_id)<=36),
    authorization_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    operation_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(operation_id)<=36),
    reservation_event_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(reservation_event_id)<=36),
    latest_event_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(latest_event_id)<=36),
    stage VARCHAR(10) NOT NULL CHECK (CHAR_LENGTH(stage)<=10),
    state_revision BIGINT NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    dispatched BIGINT NOT NULL CHECK (dispatched BETWEEN 0 AND 1),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (stage IN ('reserved','dispatched','traced')),
    CHECK ((stage='reserved' AND state_revision=1 AND dispatched=0) OR (stage='dispatched' AND state_revision=2 AND dispatched=1) OR (stage='traced' AND ((state_revision=2 AND dispatched=0) OR (state_revision=3 AND dispatched=1))))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE oauth_ceremony_custody (
    custody_id VARCHAR(36) NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(custody_id)<=36),
    authorization_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    operation_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(operation_id)<=36),
    reservation_event_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(reservation_event_id)<=36),
    latest_event_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(latest_event_id)<=36),
    generation BIGINT NOT NULL CHECK (generation BETWEEN 1 AND 9223372036854775807),
    bundle_kind VARCHAR(10) NOT NULL CHECK (CHAR_LENGTH(bundle_kind)<=10),
    bundle_revision BIGINT NOT NULL CHECK (bundle_revision BETWEEN 1 AND 9223372036854775807),
    status VARCHAR(20) NOT NULL CHECK (CHAR_LENGTH(status)<=20),
    state_revision BIGINT NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (bundle_kind IN ('pending','credential')),
    CHECK (status IN ('reserved','written','current','superseded_unretired','quarantined','deletion_pending','proven_deleted')),
    UNIQUE (authorization_id,generation,bundle_kind,bundle_revision),
    CHECK ((status='reserved' AND state_revision=1) OR (status<>'reserved' AND state_revision>1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE oauth_ceremony_validations (
    validation_digest VARCHAR(71) NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(validation_digest)<=71),
    authorization_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    operation_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(operation_id)<=36),
    source_event_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(source_event_id)<=36),
    generation BIGINT NOT NULL CHECK (generation BETWEEN 1 AND 9223372036854775807),
    bundle_revision BIGINT NOT NULL CHECK (bundle_revision BETWEEN 1 AND 9223372036854775807),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    UNIQUE (operation_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE oauth_ceremony_quarantines (
    operation_id VARCHAR(36) NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(operation_id)<=36),
    authorization_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    source_event_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(source_event_id)<=36),
    generation BIGINT NOT NULL CHECK (generation BETWEEN 1 AND 9223372036854775807),
    bundle_revision BIGINT NOT NULL CHECK (bundle_revision BETWEEN 1 AND 9223372036854775807),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE oauth_ceremony_disconnects (
    operation_id VARCHAR(36) NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(operation_id)<=36),
    authorization_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    request_event_id VARCHAR(36) NOT NULL CHECK (CHAR_LENGTH(request_event_id)<=36),
    request_lifecycle_event_id VARCHAR(36) CHECK (CHAR_LENGTH(request_lifecycle_event_id)<=36),
    retirement_event_id VARCHAR(36) CHECK (CHAR_LENGTH(retirement_event_id)<=36),
    proof_event_id VARCHAR(36) CHECK (CHAR_LENGTH(proof_event_id)<=36),
    FOREIGN KEY (request_event_id) REFERENCES events(id),
    FOREIGN KEY (request_lifecycle_event_id) REFERENCES events(id),
    FOREIGN KEY (retirement_event_id) REFERENCES events(id),
    FOREIGN KEY (proof_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX oauth_ceremony_custody_status_idx ON oauth_ceremony_custody (authorization_id,status,generation)
/
CREATE INDEX oauth_ceremony_custody_operation_idx ON oauth_ceremony_custody (operation_id)
/
CREATE INDEX oauth_ceremony_effect_operation_idx ON oauth_ceremony_effects (operation_id)
/
CREATE INDEX oauth_ceremony_operation_auth_idx ON oauth_ceremony_operations (authorization_id)
/
CREATE TABLE oauth_ceremony_projection_state (singleton BIGINT NOT NULL PRIMARY KEY CHECK (singleton=1), format_version BIGINT NOT NULL CHECK (format_version=1), complete BIGINT NOT NULL CHECK (complete IN (0,1))) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO oauth_ceremony_projection_state (singleton,format_version,complete) VALUES (1,1,0)
/
CREATE TRIGGER mysql_changed_7e7275e2c09cda19 BEFORE INSERT ON oauth_ceremony_approvals FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_7da9bad466f66c05 BEFORE UPDATE ON oauth_ceremony_approvals FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_21126a41171e596c BEFORE DELETE ON oauth_ceremony_approvals FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_b711ceb1f07368e5 BEFORE INSERT ON oauth_ceremony_custody FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_6f21f5ff23284e35 BEFORE UPDATE ON oauth_ceremony_custody FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_ae98b7395397eb80 BEFORE DELETE ON oauth_ceremony_custody FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_2dd217f9036f6bec BEFORE INSERT ON oauth_ceremony_disconnects FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_a6d8b9a58f1f1798 BEFORE UPDATE ON oauth_ceremony_disconnects FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_1b34cdc220580637 BEFORE DELETE ON oauth_ceremony_disconnects FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_95205f9f74f8fec3 BEFORE INSERT ON oauth_ceremony_effects FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_ed2ae53732302bc4 BEFORE UPDATE ON oauth_ceremony_effects FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_5bfca30dd506e969 BEFORE DELETE ON oauth_ceremony_effects FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_5c192a2fe14dd8f0 BEFORE INSERT ON oauth_ceremony_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_0b9c54d47d82eac3 BEFORE UPDATE ON oauth_ceremony_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_6e98b2dc2478d035 BEFORE DELETE ON oauth_ceremony_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_75ebde38312490c9 BEFORE INSERT ON oauth_ceremony_operations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_bdb79f0004a7bd30 BEFORE UPDATE ON oauth_ceremony_operations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_86f216acf95161eb BEFORE DELETE ON oauth_ceremony_operations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_4e4e791da11fa7c8 BEFORE INSERT ON oauth_ceremony_projection_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_be6d0fc6250726f1 BEFORE UPDATE ON oauth_ceremony_projection_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_ecb4afdf1db894fc BEFORE DELETE ON oauth_ceremony_projection_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_775e5781de14a2cf BEFORE INSERT ON oauth_ceremony_quarantines FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_97eed7210111088e BEFORE UPDATE ON oauth_ceremony_quarantines FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_e6c9be5320634977 BEFORE DELETE ON oauth_ceremony_quarantines FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_c3c22718e03fd189 BEFORE INSERT ON oauth_ceremony_validations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_09b68b6eedd4e5e8 BEFORE UPDATE ON oauth_ceremony_validations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_15c0b1d01d4632b7 BEFORE DELETE ON oauth_ceremony_validations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE UNIQUE INDEX oauth_ceremony_binding_idx ON oauth_ceremony_heads (binding_digest)
/
CREATE INDEX relations_source_event_idx ON relations (source_event_id)
/
