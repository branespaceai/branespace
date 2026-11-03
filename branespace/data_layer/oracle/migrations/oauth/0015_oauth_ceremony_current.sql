-- Native current ceremony coordinates; canonical protocol records remain in events.
-- An explicit migration-owner reducer completes the initially unavailable projection.
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_ceremony_subject_id VARCHAR2(36 CHAR) GENERATED ALWAYS AS (CASE WHEN source=''kernel.connection_authorizations.oauth'' THEN JSON_VALUE(payload_json, ''$.subject_id.stringOnly()'' RETURNING VARCHAR2(36) NULL ON ERROR) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
CREATE INDEX oauth_ceremony_subject_idx ON events (oauth_ceremony_subject_id,sequence)
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_ceremony_authorization_id VARCHAR2(36 CHAR) GENERATED ALWAYS AS (CASE WHEN source=''kernel.connection_authorizations.oauth'' THEN JSON_VALUE(payload_json, ''$.authorization_id.stringOnly()'' RETURNING VARCHAR2(36) NULL ON ERROR) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
CREATE INDEX oauth_ceremony_authorization_idx ON events (oauth_ceremony_authorization_id,sequence)
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_ceremony_connection_id VARCHAR2(37 CHAR) GENERATED ALWAYS AS (CASE WHEN source=''kernel.connection_authorizations.oauth'' AND event_type=''kernel.connection_authorization.oauth.operation.reserved'' AND JSON_VALUE(payload_json, ''$.lease_generation.numberOnly()'' RETURNING NUMBER NULL ON ERROR)=1 THEN JSON_VALUE(payload_json, ''$.connection_id.stringOnly()'' RETURNING VARCHAR2(37) NULL ON ERROR) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_ceremony_profile_id VARCHAR2(256 CHAR) GENERATED ALWAYS AS (CASE WHEN source=''kernel.connection_authorizations.oauth'' AND event_type=''kernel.connection_authorization.oauth.operation.reserved'' AND JSON_VALUE(payload_json, ''$.lease_generation.numberOnly()'' RETURNING NUMBER NULL ON ERROR)=1 THEN JSON_VALUE(payload_json, ''$.operation_record.authorization_profile_id.stringOnly()'' RETURNING VARCHAR2(256) NULL ON ERROR) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
CREATE INDEX oauth_ceremony_initial_idx ON events (oauth_ceremony_connection_id,oauth_ceremony_profile_id,sequence)
/
CREATE TABLE oauth_ceremony_heads (
    authorization_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY CHECK (length(authorization_id)<=36),
    connection_id VARCHAR2(37 BYTE) NOT NULL CHECK (length(connection_id)<=37),
    authorization_profile_id VARCHAR2(256 BYTE) NOT NULL CHECK (length(authorization_profile_id)<=256),
    initial_operation_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(initial_operation_id)<=36),
    latest_operation_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(latest_operation_id)<=36),
    binding_operation_id VARCHAR2(36 BYTE) CHECK (length(binding_operation_id)<=36),
    lease_operation_id VARCHAR2(36 BYTE) CHECK (length(lease_operation_id)<=36),
    lease_generation NUMBER(19) NOT NULL CHECK (lease_generation BETWEEN 0 AND 9223372036854775807),
    lease_unresolved NUMBER(19) NOT NULL CHECK (lease_unresolved BETWEEN 0 AND 1),
    lifecycle_state VARCHAR2(15 BYTE) NOT NULL CHECK (length(lifecycle_state)<=15),
    lifecycle_revision NUMBER(19) NOT NULL CHECK (lifecycle_revision BETWEEN 0 AND 9223372036854775807),
    lifecycle_event_id VARCHAR2(36 BYTE) CHECK (length(lifecycle_event_id)<=36),
    lifecycle_binding_event_id VARCHAR2(36 BYTE) CHECK (length(lifecycle_binding_event_id)<=36),
    lifecycle_operation_id VARCHAR2(36 BYTE) CHECK (length(lifecycle_operation_id)<=36),
    maximum_generation NUMBER(19) NOT NULL CHECK (maximum_generation BETWEEN 0 AND 9223372036854775807),
    maximum_generation_event_id VARCHAR2(36 BYTE) CHECK (length(maximum_generation_event_id)<=36),
    current_custody_id VARCHAR2(36 BYTE) CHECK (length(current_custody_id)<=36),
    binding_event_id VARCHAR2(36 BYTE) CHECK (length(binding_event_id)<=36),
    binding_digest VARCHAR2(71 BYTE) CHECK (length(binding_digest)<=71),
    pointer_event_id VARCHAR2(36 BYTE) CHECK (length(pointer_event_id)<=36),
    binding_revision NUMBER(19) NOT NULL CHECK (binding_revision BETWEEN 0 AND 9223372036854775807),
    pointer_revision NUMBER(19) NOT NULL CHECK (pointer_revision BETWEEN 0 AND 9223372036854775807),
    last_event_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(last_event_id)<=36),
    current_validation_digest VARCHAR2(71 BYTE) CHECK (length(current_validation_digest)<=71),
    current_disconnect_operation_id VARCHAR2(36 BYTE) CHECK (length(current_disconnect_operation_id)<=36),
    complete NUMBER(19) NOT NULL CHECK (complete BETWEEN 0 AND 1),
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
)
/
CREATE TABLE oauth_ceremony_operations (
    operation_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY CHECK (length(operation_id)<=36),
    authorization_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(authorization_id)<=36),
    reservation_event_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(reservation_event_id)<=36),
    latest_event_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(latest_event_id)<=36),
    callback_event_id VARCHAR2(36 BYTE) CHECK (length(callback_event_id)<=36),
    operation_kind VARCHAR2(11 BYTE) NOT NULL CHECK (length(operation_kind)<=11),
    stage VARCHAR2(18 BYTE) NOT NULL CHECK (length(stage)<=18),
    state_revision NUMBER(19) NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    outcome VARCHAR2(15 BYTE) CHECK (length(outcome)<=15),
    prior_custody_id VARCHAR2(36 BYTE) CHECK (length(prior_custody_id)<=36),
    prior_pointer_event_id VARCHAR2(36 BYTE) CHECK (length(prior_pointer_event_id)<=36),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    FOREIGN KEY (callback_event_id) REFERENCES events(id),
    CHECK (operation_kind IN ('authorize','reauthorize','refresh','reconcile','disconnect')),
    CHECK (stage IN ('reserved','discovery_approval','discovering','ceremony_approval','pending_callback','exchanging','refreshing','reconciling','disconnecting','settled')),
    CHECK (outcome IN ('no_effect','succeeded','action_required','outcome_unknown')),
    FOREIGN KEY (prior_pointer_event_id) REFERENCES events(id),
    CHECK ((stage='settled' AND outcome IS NOT NULL) OR (stage<>'settled' AND outcome IS NULL)),
    CHECK (stage IN ('reserved','settled') OR (operation_kind IN ('authorize','reauthorize') AND stage IN ('discovery_approval','discovering','ceremony_approval','pending_callback','exchanging')) OR (operation_kind='refresh' AND stage='refreshing') OR (operation_kind='reconcile' AND stage='reconciling') OR (operation_kind='disconnect' AND stage='disconnecting'))
)
/
CREATE TABLE oauth_ceremony_approvals (
    approval_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY CHECK (length(approval_id)<=36),
    authorization_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(authorization_id)<=36),
    operation_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(operation_id)<=36),
    preparation_event_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(preparation_event_id)<=36),
    latest_event_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(latest_event_id)<=36),
    phase VARCHAR2(18 BYTE) NOT NULL CHECK (length(phase)<=18),
    state VARCHAR2(11 BYTE) NOT NULL CHECK (length(state)<=11),
    state_revision NUMBER(19) NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    selection_id VARCHAR2(36 BYTE) CHECK (length(selection_id)<=36),
    registration_id VARCHAR2(36 BYTE) CHECK (length(registration_id)<=36),
    FOREIGN KEY (preparation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (phase IN ('metadata_discovery','browser_ceremony')),
    CHECK (state IN ('prepared','approved','denied','consumed','expired','invalidated')),
    UNIQUE (operation_id,phase),
    CHECK ((state='prepared' AND state_revision=1) OR (state IN ('approved','denied') AND state_revision=2) OR (state='consumed' AND state_revision=3) OR (state IN ('expired','invalidated') AND state_revision IN (2,3)))
)
/
CREATE TABLE oauth_ceremony_effects (
    effect_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY CHECK (length(effect_id)<=36),
    authorization_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(authorization_id)<=36),
    operation_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(operation_id)<=36),
    reservation_event_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(reservation_event_id)<=36),
    latest_event_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(latest_event_id)<=36),
    stage VARCHAR2(10 BYTE) NOT NULL CHECK (length(stage)<=10),
    state_revision NUMBER(19) NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    dispatched NUMBER(19) NOT NULL CHECK (dispatched BETWEEN 0 AND 1),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (stage IN ('reserved','dispatched','traced')),
    CHECK ((stage='reserved' AND state_revision=1 AND dispatched=0) OR (stage='dispatched' AND state_revision=2 AND dispatched=1) OR (stage='traced' AND ((state_revision=2 AND dispatched=0) OR (state_revision=3 AND dispatched=1))))
)
/
CREATE TABLE oauth_ceremony_custody (
    custody_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY CHECK (length(custody_id)<=36),
    authorization_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(authorization_id)<=36),
    operation_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(operation_id)<=36),
    reservation_event_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(reservation_event_id)<=36),
    latest_event_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(latest_event_id)<=36),
    generation NUMBER(19) NOT NULL CHECK (generation BETWEEN 1 AND 9223372036854775807),
    bundle_kind VARCHAR2(10 BYTE) NOT NULL CHECK (length(bundle_kind)<=10),
    bundle_revision NUMBER(19) NOT NULL CHECK (bundle_revision BETWEEN 1 AND 9223372036854775807),
    status VARCHAR2(20 BYTE) NOT NULL CHECK (length(status)<=20),
    state_revision NUMBER(19) NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (bundle_kind IN ('pending','credential')),
    CHECK (status IN ('reserved','written','current','superseded_unretired','quarantined','deletion_pending','proven_deleted')),
    UNIQUE (authorization_id,generation,bundle_kind,bundle_revision),
    CHECK ((status='reserved' AND state_revision=1) OR (status<>'reserved' AND state_revision>1))
)
/
CREATE TABLE oauth_ceremony_validations (
    validation_digest VARCHAR2(71 BYTE) NOT NULL PRIMARY KEY CHECK (length(validation_digest)<=71),
    authorization_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(authorization_id)<=36),
    operation_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(operation_id)<=36),
    source_event_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(source_event_id)<=36),
    generation NUMBER(19) NOT NULL CHECK (generation BETWEEN 1 AND 9223372036854775807),
    bundle_revision NUMBER(19) NOT NULL CHECK (bundle_revision BETWEEN 1 AND 9223372036854775807),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    UNIQUE (operation_id)
)
/
CREATE TABLE oauth_ceremony_quarantines (
    operation_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY CHECK (length(operation_id)<=36),
    authorization_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(authorization_id)<=36),
    source_event_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(source_event_id)<=36),
    generation NUMBER(19) NOT NULL CHECK (generation BETWEEN 1 AND 9223372036854775807),
    bundle_revision NUMBER(19) NOT NULL CHECK (bundle_revision BETWEEN 1 AND 9223372036854775807),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE TABLE oauth_ceremony_disconnects (
    operation_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY CHECK (length(operation_id)<=36),
    authorization_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(authorization_id)<=36),
    request_event_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(request_event_id)<=36),
    request_lifecycle_event_id VARCHAR2(36 BYTE) CHECK (length(request_lifecycle_event_id)<=36),
    retirement_event_id VARCHAR2(36 BYTE) CHECK (length(retirement_event_id)<=36),
    proof_event_id VARCHAR2(36 BYTE) CHECK (length(proof_event_id)<=36),
    FOREIGN KEY (request_event_id) REFERENCES events(id),
    FOREIGN KEY (request_lifecycle_event_id) REFERENCES events(id),
    FOREIGN KEY (retirement_event_id) REFERENCES events(id),
    FOREIGN KEY (proof_event_id) REFERENCES events(id)
)
/
CREATE INDEX oauth_ceremony_custody_status_idx ON oauth_ceremony_custody (authorization_id,status,generation)
/
CREATE INDEX oauth_ceremony_custody_operation_idx ON oauth_ceremony_custody (operation_id)
/
CREATE INDEX oauth_ceremony_effect_operation_idx ON oauth_ceremony_effects (operation_id)
/
CREATE INDEX oauth_ceremony_operation_auth_idx ON oauth_ceremony_operations (authorization_id)
/
CREATE TABLE oauth_ceremony_projection_state (singleton NUMBER(19) NOT NULL PRIMARY KEY CHECK (singleton=1), format_version NUMBER(19) NOT NULL CHECK (format_version=1), complete NUMBER(19) NOT NULL CHECK (complete IN (0,1)))
/
INSERT INTO oauth_ceremony_projection_state (singleton,format_version,complete) VALUES (1,1,0)
/
CREATE TRIGGER ORACLE_CHANGED_2EBD61D78C5D BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_CEREMONY_APPROVALS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_400226627916 BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_CEREMONY_CUSTODY BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_EF24FBDE66D7 BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_CEREMONY_DISCONNECTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_DA5EC6B5E6F9 BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_CEREMONY_EFFECTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_437A8826D7EA BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_CEREMONY_HEADS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_B537C53AC243 BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_CEREMONY_OPERATIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_8569B66BDA22 BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_CEREMONY_PROJECTION_STATE BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_5BC70BB23222 BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_CEREMONY_QUARANTINES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_11E82D58099F BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_CEREMONY_VALIDATIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE UNIQUE INDEX oauth_ceremony_binding_idx ON oauth_ceremony_heads (binding_digest)
/
CREATE INDEX relations_source_event_idx ON relations (source_event_id)
/
