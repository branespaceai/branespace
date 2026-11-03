-- Native current ceremony coordinates; canonical protocol records remain in events.
-- An explicit migration-owner reducer completes the initially unavailable projection.
ALTER TABLE events ADD COLUMN oauth_ceremony_subject_id TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN source='kernel.connection_authorizations.oauth' AND jsonb_typeof(payload_json::jsonb -> 'subject_id')='string' AND length(payload_json::jsonb ->> 'subject_id')<=36 THEN (payload_json::jsonb ->> 'subject_id') COLLATE "C" END) STORED;

CREATE INDEX oauth_ceremony_subject_idx ON events (oauth_ceremony_subject_id,sequence);

ALTER TABLE events ADD COLUMN oauth_ceremony_authorization_id TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN source='kernel.connection_authorizations.oauth' AND jsonb_typeof(payload_json::jsonb -> 'authorization_id')='string' AND length(payload_json::jsonb ->> 'authorization_id')<=36 THEN (payload_json::jsonb ->> 'authorization_id') COLLATE "C" END) STORED;

CREATE INDEX oauth_ceremony_authorization_idx ON events (oauth_ceremony_authorization_id,sequence);

ALTER TABLE events ADD COLUMN oauth_ceremony_connection_id TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN source='kernel.connection_authorizations.oauth' AND event_type='kernel.connection_authorization.oauth.operation.reserved' AND payload_json::jsonb -> 'lease_generation'='1'::jsonb AND jsonb_typeof(payload_json::jsonb #> '{connection_id}')='string' AND length(payload_json::jsonb #>> '{connection_id}')<=37 THEN (payload_json::jsonb #>> '{connection_id}') COLLATE "C" END) STORED;

ALTER TABLE events ADD COLUMN oauth_ceremony_profile_id TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN source='kernel.connection_authorizations.oauth' AND event_type='kernel.connection_authorization.oauth.operation.reserved' AND payload_json::jsonb -> 'lease_generation'='1'::jsonb AND jsonb_typeof(payload_json::jsonb #> '{operation_record,authorization_profile_id}')='string' AND length(payload_json::jsonb #>> '{operation_record,authorization_profile_id}')<=256 THEN (payload_json::jsonb #>> '{operation_record,authorization_profile_id}') COLLATE "C" END) STORED;

CREATE INDEX oauth_ceremony_initial_idx ON events (oauth_ceremony_connection_id,oauth_ceremony_profile_id,sequence);

CREATE TABLE oauth_ceremony_heads (
    authorization_id TEXT COLLATE "C" NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(authorization_id)<=36),
    connection_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(connection_id)<=37),
    authorization_profile_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(authorization_profile_id)<=256),
    initial_operation_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(initial_operation_id)<=36),
    latest_operation_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(latest_operation_id)<=36),
    binding_operation_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(binding_operation_id)<=36),
    lease_operation_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(lease_operation_id)<=36),
    lease_generation BIGINT NOT NULL CHECK (lease_generation BETWEEN 0 AND 9223372036854775807),
    lease_unresolved BIGINT NOT NULL CHECK (lease_unresolved BETWEEN 0 AND 1),
    lifecycle_state TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(lifecycle_state)<=15),
    lifecycle_revision BIGINT NOT NULL CHECK (lifecycle_revision BETWEEN 0 AND 9223372036854775807),
    lifecycle_event_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(lifecycle_event_id)<=36),
    lifecycle_binding_event_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(lifecycle_binding_event_id)<=36),
    lifecycle_operation_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(lifecycle_operation_id)<=36),
    maximum_generation BIGINT NOT NULL CHECK (maximum_generation BETWEEN 0 AND 9223372036854775807),
    maximum_generation_event_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(maximum_generation_event_id)<=36),
    current_custody_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(current_custody_id)<=36),
    binding_event_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(binding_event_id)<=36),
    binding_digest TEXT COLLATE "C" CHECK (CHAR_LENGTH(binding_digest)<=71),
    pointer_event_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(pointer_event_id)<=36),
    binding_revision BIGINT NOT NULL CHECK (binding_revision BETWEEN 0 AND 9223372036854775807),
    pointer_revision BIGINT NOT NULL CHECK (pointer_revision BETWEEN 0 AND 9223372036854775807),
    last_event_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(last_event_id)<=36),
    current_validation_digest TEXT COLLATE "C" CHECK (CHAR_LENGTH(current_validation_digest)<=71),
    current_disconnect_operation_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(current_disconnect_operation_id)<=36),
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
);

CREATE TABLE oauth_ceremony_operations (
    operation_id TEXT COLLATE "C" NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(operation_id)<=36),
    authorization_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    reservation_event_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(reservation_event_id)<=36),
    latest_event_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(latest_event_id)<=36),
    callback_event_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(callback_event_id)<=36),
    operation_kind TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(operation_kind)<=11),
    stage TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(stage)<=18),
    state_revision BIGINT NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    outcome TEXT COLLATE "C" CHECK (CHAR_LENGTH(outcome)<=15),
    prior_custody_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(prior_custody_id)<=36),
    prior_pointer_event_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(prior_pointer_event_id)<=36),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    FOREIGN KEY (callback_event_id) REFERENCES events(id),
    CHECK (operation_kind IN ('authorize','reauthorize','refresh','reconcile','disconnect')),
    CHECK (stage IN ('reserved','discovery_approval','discovering','ceremony_approval','pending_callback','exchanging','refreshing','reconciling','disconnecting','settled')),
    CHECK (outcome IN ('no_effect','succeeded','action_required','outcome_unknown')),
    FOREIGN KEY (prior_pointer_event_id) REFERENCES events(id),
    CHECK ((stage='settled' AND outcome IS NOT NULL) OR (stage<>'settled' AND outcome IS NULL)),
    CHECK (stage IN ('reserved','settled') OR (operation_kind IN ('authorize','reauthorize') AND stage IN ('discovery_approval','discovering','ceremony_approval','pending_callback','exchanging')) OR (operation_kind='refresh' AND stage='refreshing') OR (operation_kind='reconcile' AND stage='reconciling') OR (operation_kind='disconnect' AND stage='disconnecting'))
);

CREATE TABLE oauth_ceremony_approvals (
    approval_id TEXT COLLATE "C" NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(approval_id)<=36),
    authorization_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    operation_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(operation_id)<=36),
    preparation_event_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(preparation_event_id)<=36),
    latest_event_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(latest_event_id)<=36),
    phase TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(phase)<=18),
    state TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(state)<=11),
    state_revision BIGINT NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    selection_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(selection_id)<=36),
    registration_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(registration_id)<=36),
    FOREIGN KEY (preparation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (phase IN ('metadata_discovery','browser_ceremony')),
    CHECK (state IN ('prepared','approved','denied','consumed','expired','invalidated')),
    UNIQUE (operation_id,phase),
    CHECK ((state='prepared' AND state_revision=1) OR (state IN ('approved','denied') AND state_revision=2) OR (state='consumed' AND state_revision=3) OR (state IN ('expired','invalidated') AND state_revision IN (2,3)))
);

CREATE TABLE oauth_ceremony_effects (
    effect_id TEXT COLLATE "C" NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(effect_id)<=36),
    authorization_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    operation_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(operation_id)<=36),
    reservation_event_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(reservation_event_id)<=36),
    latest_event_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(latest_event_id)<=36),
    stage TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(stage)<=10),
    state_revision BIGINT NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    dispatched BIGINT NOT NULL CHECK (dispatched BETWEEN 0 AND 1),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (stage IN ('reserved','dispatched','traced')),
    CHECK ((stage='reserved' AND state_revision=1 AND dispatched=0) OR (stage='dispatched' AND state_revision=2 AND dispatched=1) OR (stage='traced' AND ((state_revision=2 AND dispatched=0) OR (state_revision=3 AND dispatched=1))))
);

CREATE TABLE oauth_ceremony_custody (
    custody_id TEXT COLLATE "C" NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(custody_id)<=36),
    authorization_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    operation_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(operation_id)<=36),
    reservation_event_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(reservation_event_id)<=36),
    latest_event_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(latest_event_id)<=36),
    generation BIGINT NOT NULL CHECK (generation BETWEEN 1 AND 9223372036854775807),
    bundle_kind TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(bundle_kind)<=10),
    bundle_revision BIGINT NOT NULL CHECK (bundle_revision BETWEEN 1 AND 9223372036854775807),
    status TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(status)<=20),
    state_revision BIGINT NOT NULL CHECK (state_revision BETWEEN 1 AND 9223372036854775807),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (bundle_kind IN ('pending','credential')),
    CHECK (status IN ('reserved','written','current','superseded_unretired','quarantined','deletion_pending','proven_deleted')),
    UNIQUE (authorization_id,generation,bundle_kind,bundle_revision),
    CHECK ((status='reserved' AND state_revision=1) OR (status<>'reserved' AND state_revision>1))
);

CREATE TABLE oauth_ceremony_validations (
    validation_digest TEXT COLLATE "C" NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(validation_digest)<=71),
    authorization_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    operation_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(operation_id)<=36),
    source_event_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(source_event_id)<=36),
    generation BIGINT NOT NULL CHECK (generation BETWEEN 1 AND 9223372036854775807),
    bundle_revision BIGINT NOT NULL CHECK (bundle_revision BETWEEN 1 AND 9223372036854775807),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    UNIQUE (operation_id)
);

CREATE TABLE oauth_ceremony_quarantines (
    operation_id TEXT COLLATE "C" NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(operation_id)<=36),
    authorization_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    source_event_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(source_event_id)<=36),
    generation BIGINT NOT NULL CHECK (generation BETWEEN 1 AND 9223372036854775807),
    bundle_revision BIGINT NOT NULL CHECK (bundle_revision BETWEEN 1 AND 9223372036854775807),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE TABLE oauth_ceremony_disconnects (
    operation_id TEXT COLLATE "C" NOT NULL PRIMARY KEY CHECK (CHAR_LENGTH(operation_id)<=36),
    authorization_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(authorization_id)<=36),
    request_event_id TEXT COLLATE "C" NOT NULL CHECK (CHAR_LENGTH(request_event_id)<=36),
    request_lifecycle_event_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(request_lifecycle_event_id)<=36),
    retirement_event_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(retirement_event_id)<=36),
    proof_event_id TEXT COLLATE "C" CHECK (CHAR_LENGTH(proof_event_id)<=36),
    FOREIGN KEY (request_event_id) REFERENCES events(id),
    FOREIGN KEY (request_lifecycle_event_id) REFERENCES events(id),
    FOREIGN KEY (retirement_event_id) REFERENCES events(id),
    FOREIGN KEY (proof_event_id) REFERENCES events(id)
);

CREATE INDEX oauth_ceremony_custody_status_idx ON oauth_ceremony_custody (authorization_id,status,generation);

CREATE INDEX oauth_ceremony_custody_operation_idx ON oauth_ceremony_custody (operation_id);

CREATE INDEX oauth_ceremony_effect_operation_idx ON oauth_ceremony_effects (operation_id);

CREATE INDEX oauth_ceremony_operation_auth_idx ON oauth_ceremony_operations (authorization_id);

CREATE TABLE oauth_ceremony_projection_state (singleton BIGINT NOT NULL PRIMARY KEY CHECK (singleton=1), format_version BIGINT NOT NULL CHECK (format_version=1), complete BIGINT NOT NULL CHECK (complete IN (0,1)));

INSERT INTO oauth_ceremony_projection_state (singleton,format_version,complete) VALUES (1,1,0);

CREATE UNIQUE INDEX oauth_ceremony_binding_idx ON oauth_ceremony_heads (binding_digest);

CREATE INDEX relations_source_event_idx ON relations (source_event_id);

