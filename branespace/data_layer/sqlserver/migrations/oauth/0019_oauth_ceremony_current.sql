-- Native current ceremony coordinates; canonical protocol records remain in events.
-- An explicit migration-owner reducer completes the initially unavailable projection.
ALTER TABLE events ADD oauth_ceremony_subject_id AS (CASE WHEN source='kernel.connection_authorizations.oauth' AND DATALENGTH(JSON_VALUE(payload_json, '$.subject_id'))<=72 THEN CONVERT(nvarchar(36),JSON_VALUE(payload_json, '$.subject_id')) END) PERSISTED
/
CREATE INDEX oauth_ceremony_subject_idx ON events (oauth_ceremony_subject_id,sequence)
/
ALTER TABLE events ADD oauth_ceremony_authorization_id AS (CASE WHEN source='kernel.connection_authorizations.oauth' AND DATALENGTH(JSON_VALUE(payload_json, '$.authorization_id'))<=72 THEN CONVERT(nvarchar(36),JSON_VALUE(payload_json, '$.authorization_id')) END) PERSISTED
/
CREATE INDEX oauth_ceremony_authorization_idx ON events (oauth_ceremony_authorization_id,sequence)
/
ALTER TABLE events ADD oauth_ceremony_connection_id AS (CASE WHEN source='kernel.connection_authorizations.oauth' AND event_type='kernel.connection_authorization.oauth.operation.reserved' AND JSON_VALUE(payload_json, '$.lease_generation')='1' AND DATALENGTH(JSON_VALUE(payload_json, '$.connection_id'))<=74 THEN CONVERT(nvarchar(37),JSON_VALUE(payload_json, '$.connection_id')) END) PERSISTED
/
ALTER TABLE events ADD oauth_ceremony_profile_id AS (CASE WHEN source='kernel.connection_authorizations.oauth' AND event_type='kernel.connection_authorization.oauth.operation.reserved' AND JSON_VALUE(payload_json, '$.lease_generation')='1' AND DATALENGTH(JSON_VALUE(payload_json, '$.operation_record.authorization_profile_id'))<=512 THEN CONVERT(nvarchar(256),JSON_VALUE(payload_json, '$.operation_record.authorization_profile_id')) END) PERSISTED
/
CREATE INDEX oauth_ceremony_initial_idx ON events (oauth_ceremony_connection_id,oauth_ceremony_profile_id,sequence)
/
CREATE TABLE oauth_ceremony_heads (
    authorization_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(authorization_id)<=72),
    connection_id nvarchar(37) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(connection_id)<=74),
    authorization_profile_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(authorization_profile_id)<=512),
    initial_operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(initial_operation_id)<=72),
    latest_operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(latest_operation_id)<=72),
    binding_operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(binding_operation_id)<=72),
    lease_operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(lease_operation_id)<=72),
    lease_generation BIGINT NOT NULL CHECK (lease_generation BETWEEN 0 AND 9223372036854775807),
    lease_unresolved BIGINT NOT NULL CHECK (lease_unresolved BETWEEN 0 AND 1),
    lifecycle_state nvarchar(15) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(lifecycle_state)<=30),
    lifecycle_revision BIGINT NOT NULL CHECK (lifecycle_revision BETWEEN 0 AND 9223372036854775807),
    lifecycle_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(lifecycle_event_id)<=72),
    lifecycle_binding_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(lifecycle_binding_event_id)<=72),
    lifecycle_operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(lifecycle_operation_id)<=72),
    maximum_generation BIGINT NOT NULL CHECK (maximum_generation BETWEEN 0 AND 9223372036854775807),
    maximum_generation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(maximum_generation_event_id)<=72),
    current_custody_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(current_custody_id)<=72),
    binding_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(binding_event_id)<=72),
    binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(binding_digest)<=142),
    pointer_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(pointer_event_id)<=72),
    binding_revision BIGINT NOT NULL CHECK (binding_revision BETWEEN 0 AND 9223372036854775807),
    pointer_revision BIGINT NOT NULL CHECK (pointer_revision BETWEEN 0 AND 9223372036854775807),
    last_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(last_event_id)<=72),
    current_validation_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(current_validation_digest)<=142),
    current_disconnect_operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(current_disconnect_operation_id)<=72),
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
)
/
CREATE TABLE oauth_ceremony_operations (
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(operation_id)<=72),
    authorization_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(authorization_id)<=72),
    reservation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(reservation_event_id)<=72),
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(latest_event_id)<=72),
    callback_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(callback_event_id)<=72),
    operation_kind nvarchar(11) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(operation_kind)<=22),
    stage nvarchar(18) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(stage)<=36),
    state_revision BIGINT NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    outcome nvarchar(15) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(outcome)<=30),
    prior_custody_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(prior_custody_id)<=72),
    prior_pointer_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(prior_pointer_event_id)<=72),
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
    approval_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(approval_id)<=72),
    authorization_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(authorization_id)<=72),
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(operation_id)<=72),
    preparation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(preparation_event_id)<=72),
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(latest_event_id)<=72),
    phase nvarchar(18) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(phase)<=36),
    state nvarchar(11) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(state)<=22),
    state_revision BIGINT NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    selection_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(selection_id)<=72),
    registration_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(registration_id)<=72),
    FOREIGN KEY (preparation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (phase IN ('metadata_discovery','browser_ceremony')),
    CHECK (state IN ('prepared','approved','denied','consumed','expired','invalidated')),
    UNIQUE (operation_id,phase),
    CHECK ((state='prepared' AND state_revision=1) OR (state IN ('approved','denied') AND state_revision=2) OR (state='consumed' AND state_revision=3) OR (state IN ('expired','invalidated') AND state_revision IN (2,3)))
)
/
CREATE TABLE oauth_ceremony_effects (
    effect_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(effect_id)<=72),
    authorization_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(authorization_id)<=72),
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(operation_id)<=72),
    reservation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(reservation_event_id)<=72),
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(latest_event_id)<=72),
    stage nvarchar(10) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(stage)<=20),
    state_revision BIGINT NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    dispatched BIGINT NOT NULL CHECK (dispatched BETWEEN 0 AND 1),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (stage IN ('reserved','dispatched','traced')),
    CHECK ((stage='reserved' AND state_revision=1 AND dispatched=0) OR (stage='dispatched' AND state_revision=2 AND dispatched=1) OR (stage='traced' AND ((state_revision=2 AND dispatched=0) OR (state_revision=3 AND dispatched=1))))
)
/
CREATE TABLE oauth_ceremony_custody (
    custody_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(custody_id)<=72),
    authorization_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(authorization_id)<=72),
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(operation_id)<=72),
    reservation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(reservation_event_id)<=72),
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(latest_event_id)<=72),
    generation BIGINT NOT NULL CHECK (generation BETWEEN 1 AND 9223372036854775807),
    bundle_kind nvarchar(10) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(bundle_kind)<=20),
    bundle_revision BIGINT NOT NULL CHECK (bundle_revision BETWEEN 1 AND 9223372036854775807),
    status nvarchar(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(status)<=40),
    state_revision BIGINT NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (bundle_kind IN ('pending','credential')),
    CHECK (status IN ('reserved','written','current','superseded_unretired','quarantined','deletion_pending','proven_deleted')),
    UNIQUE (authorization_id,generation,bundle_kind,bundle_revision),
    CHECK ((status='reserved' AND state_revision=1) OR (status<>'reserved' AND state_revision>1))
)
/
CREATE TABLE oauth_ceremony_validations (
    validation_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(validation_digest)<=142),
    authorization_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(authorization_id)<=72),
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(operation_id)<=72),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(source_event_id)<=72),
    generation BIGINT NOT NULL CHECK (generation BETWEEN 1 AND 9223372036854775807),
    bundle_revision BIGINT NOT NULL CHECK (bundle_revision BETWEEN 1 AND 9223372036854775807),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    UNIQUE (operation_id)
)
/
CREATE TABLE oauth_ceremony_quarantines (
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(operation_id)<=72),
    authorization_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(authorization_id)<=72),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(source_event_id)<=72),
    generation BIGINT NOT NULL CHECK (generation BETWEEN 1 AND 9223372036854775807),
    bundle_revision BIGINT NOT NULL CHECK (bundle_revision BETWEEN 1 AND 9223372036854775807),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE TABLE oauth_ceremony_disconnects (
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(operation_id)<=72),
    authorization_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(authorization_id)<=72),
    request_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(request_event_id)<=72),
    request_lifecycle_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(request_lifecycle_event_id)<=72),
    retirement_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(retirement_event_id)<=72),
    proof_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(proof_event_id)<=72),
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
CREATE TABLE oauth_ceremony_projection_state (singleton BIGINT NOT NULL PRIMARY KEY CHECK (singleton=1), format_version BIGINT NOT NULL CHECK (format_version=1), complete BIGINT NOT NULL CHECK (complete IN (0,1)))
/
INSERT INTO oauth_ceremony_projection_state (singleton,format_version,complete) VALUES (1,1,0)
/
CREATE TRIGGER core_changed_919420490c9055fe ON oauth_ceremony_approvals AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_c26a039e592766c6 ON oauth_ceremony_custody AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_a9cf7053e577ed0e ON oauth_ceremony_disconnects AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_3f305717ce66e82d ON oauth_ceremony_effects AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_5d3a91350ea723b3 ON oauth_ceremony_heads AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_440ce93dd279775d ON oauth_ceremony_operations AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_792e39b60b4300c6 ON oauth_ceremony_projection_state AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_673cad02678b82bf ON oauth_ceremony_quarantines AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_517962d98c345f66 ON oauth_ceremony_validations AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE UNIQUE INDEX oauth_ceremony_binding_idx ON oauth_ceremony_heads (binding_digest) WHERE binding_digest IS NOT NULL
/
CREATE INDEX relations_source_event_idx ON relations (source_event_id)
/
