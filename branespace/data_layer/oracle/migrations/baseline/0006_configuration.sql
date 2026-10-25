-- ADR-129 registry-source facts belong to the selected Core store. These are
-- derived normalized projections; complete source snapshots remain in events.
CREATE TABLE plugin_registry_sources (
    source_id VARCHAR2(48 BYTE) PRIMARY KEY CHECK (REGEXP_LIKE(source_id,'^registry_source_[0-9a-f]{32}$','c')),
    kind VARCHAR2(8 BYTE) NOT NULL CHECK (kind IN ('official', 'custom')),
    registry_id VARCHAR2(255 BYTE) NOT NULL CHECK (
        LENGTHB(registry_id) BETWEEN 1 AND 255 AND registry_id = TRIM(registry_id)
    ),
    display_name VARCHAR2(128 BYTE) NOT NULL CHECK (
        LENGTHB(display_name) BETWEEN 1 AND 128 AND display_name = TRIM(display_name)
    ),
    base_url VARCHAR2(2048 BYTE) NOT NULL CHECK (
        LENGTHB(base_url) BETWEEN 1 AND 2048 AND base_url = TRIM(base_url)
        AND SUBSTR(base_url,-1) <> '/'
    ),
    api_base_url VARCHAR2(2048 BYTE) NOT NULL CHECK (
        LENGTHB(api_base_url) BETWEEN 1 AND 2048 AND api_base_url = TRIM(api_base_url)
        AND SUBSTR(api_base_url,-1) <> '/'
    ),
    protocol_version VARCHAR2(3 BYTE) NOT NULL CHECK (protocol_version = '1.0'),
    anonymous_access NUMBER(1) NOT NULL CHECK (anonymous_access=1),
    enabled NUMBER(1) NOT NULL CHECK (enabled IN (0,1)),
    priority NUMBER(4) NOT NULL CHECK (priority BETWEEN 0 AND 1000),
    allow_insecure_http NUMBER(1) NOT NULL CHECK (allow_insecure_http IN (0,1)),
    identity_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(identity_digest,'^sha256:[0-9a-f]{64}$','c')),
    revision VARCHAR2(36 BYTE) NOT NULL UNIQUE CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    status VARCHAR2(21 BYTE) NOT NULL CHECK (status IN ('active', 'deleted')),
    created_at VARCHAR2(24 BYTE) NOT NULL CHECK (
        REGEXP_LIKE(created_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')
    ),
    updated_at VARCHAR2(24 BYTE) NOT NULL CHECK (
        REGEXP_LIKE(updated_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')
    ),
    deleted_at VARCHAR2(24 BYTE) CHECK (
        deleted_at IS NULL
        OR REGEXP_LIKE(deleted_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')
    ),
    CHECK (updated_at >= created_at),
    CHECK (api_base_url = base_url || '/api/registry/v1'),
    CHECK (
        (SUBSTR(base_url,1,7) = 'http://' AND allow_insecure_http=1)
        OR (SUBSTR(base_url,1,8) = 'https://' AND allow_insecure_http=0)
    ),
    CHECK (kind <> 'official' OR SUBSTR(base_url,1,8) = 'https://'),
    CHECK (
        (status = 'active' AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at = updated_at)
    )
)
/
CREATE UNIQUE INDEX plugin_registry_sources_active_base_url_unique
ON plugin_registry_sources (CASE WHEN status='active' THEN base_url END)
/
CREATE UNIQUE INDEX plugin_registry_sources_active_registry_id_unique
ON plugin_registry_sources (CASE WHEN status='active' THEN registry_id END)
/
CREATE INDEX plugin_registry_sources_status_id_idx
ON plugin_registry_sources (status, source_id)
/
CREATE TABLE plugin_registry_source_trusted_keys (
    source_id VARCHAR2(48 BYTE) NOT NULL REFERENCES plugin_registry_sources(source_id),
    key_id VARCHAR2(128 BYTE) NOT NULL CHECK (
        LENGTHB(key_id) BETWEEN 1 AND 128 AND key_id = TRIM(key_id)
    ),
    algorithm VARCHAR2(7 BYTE) NOT NULL CHECK (algorithm = 'ed25519'),
    public_key VARCHAR2(683 BYTE) NOT NULL CHECK (LENGTHB(public_key) BETWEEN 1 AND 683),
    fingerprint VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(fingerprint,'^sha256:[0-9a-f]{64}$','c')),
    status VARCHAR2(21 BYTE) NOT NULL CHECK (status IN ('active', 'retired', 'prototype-placeholder')),
    PRIMARY KEY (source_id, key_id)
)
/
CREATE INDEX plugin_registry_source_trusted_keys_status_idx
ON plugin_registry_source_trusted_keys (source_id, status, key_id)
/
-- Local Shell public keys and canonical lifecycle; no reusable login secret.
CREATE TABLE local_shell_browser_bindings (
    binding_id VARCHAR2(36 BYTE) PRIMARY KEY CHECK (REGEXP_LIKE(binding_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    binding_brane_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES branes(id)
        CHECK (REGEXP_LIKE(binding_brane_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    installation_id VARCHAR2(36 BYTE) NOT NULL CHECK (REGEXP_LIKE(installation_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    actor_id VARCHAR2(19 BYTE) NOT NULL CHECK (actor_id='local.node.operator'),
    shell_origin VARCHAR2(22 BYTE) NOT NULL CHECK (
        REGEXP_LIKE(shell_origin,'^http://127[.]0[.]0[.]1:[1-9][0-9]{0,4}$','c')
        AND TO_NUMBER(SUBSTR(shell_origin,18) DEFAULT NULL ON CONVERSION ERROR) BETWEEN 1 AND 65535),
    credential_schema VARCHAR2(46 BYTE) NOT NULL
        CHECK (credential_schema='shell.browser_binding_credential.ecdsa_p256.v2'),
    public_spki_base64url VARCHAR2(122 BYTE) NOT NULL
        CHECK (REGEXP_LIKE(public_spki_base64url,'^[A-Za-z0-9_-]{122}$','c')),
    registration_request_id VARCHAR2(36 BYTE) NOT NULL UNIQUE
        CHECK (REGEXP_LIKE(registration_request_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    registration_grant_id VARCHAR2(36 BYTE) NOT NULL UNIQUE
        CHECK (REGEXP_LIKE(registration_grant_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    registered_event_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    registered_at VARCHAR2(24 BYTE) NOT NULL CHECK (REGEXP_LIKE(registered_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')),
    lifecycle_state VARCHAR2(7 BYTE) NOT NULL CHECK (lifecycle_state IN ('active','revoked')),
    latest_lifecycle_event_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    revocation_request_id VARCHAR2(36 BYTE) UNIQUE CHECK (REGEXP_LIKE(revocation_request_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    revoked_event_id VARCHAR2(512 CHAR) UNIQUE REFERENCES events(id),
    revocation_reason_code VARCHAR2(21 BYTE) CHECK (revocation_reason_code IN (
        'user_requested','key_lost','origin_rebound','installation_replaced','credential_migrated')),
    revoked_at VARCHAR2(24 BYTE) CHECK (REGEXP_LIKE(revoked_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')),
    last_used_at VARCHAR2(24 BYTE) CHECK (REGEXP_LIKE(last_used_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')),
    CHECK ((lifecycle_state='active' AND latest_lifecycle_event_id=registered_event_id
        AND revocation_request_id IS NULL AND revoked_event_id IS NULL
        AND revocation_reason_code IS NULL AND revoked_at IS NULL)
        OR (lifecycle_state='revoked' AND revocation_request_id IS NOT NULL
        AND revoked_event_id IS NOT NULL AND latest_lifecycle_event_id=revoked_event_id
        AND revocation_reason_code IS NOT NULL AND revoked_at IS NOT NULL))
)
/
CREATE INDEX shell_bindings_installation ON local_shell_browser_bindings(installation_id,lifecycle_state)
/
CREATE INDEX shell_bindings_origin ON local_shell_browser_bindings(installation_id,shell_origin,lifecycle_state)
/
CREATE TRIGGER shell_binding_lifecycle BEFORE UPDATE ON local_shell_browser_bindings FOR EACH ROW
BEGIN
    IF :OLD.lifecycle_state='revoked' THEN
        RAISE_APPLICATION_ERROR(-20031,'Browser binding revocation is terminal');
    END IF;
    IF :OLD.binding_id<>:NEW.binding_id OR :NEW.binding_id IS NULL
        OR :OLD.binding_brane_id<>:NEW.binding_brane_id OR :NEW.binding_brane_id IS NULL
        OR :OLD.installation_id<>:NEW.installation_id OR :NEW.installation_id IS NULL
        OR :OLD.actor_id<>:NEW.actor_id OR :NEW.actor_id IS NULL
        OR :OLD.shell_origin<>:NEW.shell_origin OR :NEW.shell_origin IS NULL
        OR :OLD.credential_schema<>:NEW.credential_schema OR :NEW.credential_schema IS NULL
        OR :OLD.public_spki_base64url<>:NEW.public_spki_base64url OR :NEW.public_spki_base64url IS NULL
        OR :OLD.registration_request_id<>:NEW.registration_request_id OR :NEW.registration_request_id IS NULL
        OR :OLD.registration_grant_id<>:NEW.registration_grant_id OR :NEW.registration_grant_id IS NULL
        OR :OLD.registered_event_id<>:NEW.registered_event_id OR :NEW.registered_event_id IS NULL
        OR :OLD.registered_at<>:NEW.registered_at OR :NEW.registered_at IS NULL THEN
        RAISE_APPLICATION_ERROR(-20031,'Browser binding identity is immutable');
    END IF;
END;
/
CREATE INDEX shell_registration_binding_id ON events (
    CASE WHEN event_type='kernel.local_shell_browser_binding.registered.v1'
      THEN JSON_VALUE(payload_json,'$.binding_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) END,
    sequence
)
/
CREATE INDEX shell_registration_binding_brane_id ON events (
    CASE WHEN event_type='kernel.local_shell_browser_binding.registered.v1'
      THEN JSON_VALUE(payload_json,'$.binding_brane_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) END,
    sequence
)
/
CREATE INDEX shell_registration_registration_request_id ON events (
    CASE WHEN event_type='kernel.local_shell_browser_binding.registered.v1'
      THEN JSON_VALUE(payload_json,'$.registration_request_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) END,
    sequence
)
/
CREATE INDEX shell_registration_registration_grant_id ON events (
    CASE WHEN event_type='kernel.local_shell_browser_binding.registered.v1'
      THEN JSON_VALUE(payload_json,'$.registration_grant_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) END,
    sequence
)
/
CREATE INDEX shell_registration_installation_id ON events (
    CASE WHEN event_type='kernel.local_shell_browser_binding.registered.v1'
      THEN JSON_VALUE(payload_json,'$.installation_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) END,
    sequence
)
/
-- Content-free observations remain canonical events; these tables are projections.
CREATE UNIQUE INDEX events_native_stat_invocation ON events (
    CASE WHEN event_type='kernel.native_stats.recorded' AND source='kernel.native_stats'
      THEN JSON_VALUE(payload_json,'$.invocation_id.stringOnly()' RETURNING VARCHAR2(255 CHAR) NULL ON ERROR)
    END
)
/
CREATE TABLE native_stat_metrics (
    metric_id VARCHAR2(255 CHAR) PRIMARY KEY,
    label CLOB NOT NULL,
    unit CLOB NOT NULL,
    numeric_kind VARCHAR2(7 BYTE) NOT NULL CHECK (numeric_kind IN ('integer','real'))
)
/
INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind)
VALUES('ai.tokens.input','Input tokens','tokens','integer')
/
INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind)
VALUES('ai.tokens.output','Output tokens','tokens','integer')
/
CREATE TABLE native_stat_observations (
    source_event_id VARCHAR2(512 CHAR) PRIMARY KEY REFERENCES events(id),
    invocation_id VARCHAR2(255 CHAR) NOT NULL UNIQUE
)
/
CREATE TABLE native_stat_values (
    source_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES native_stat_observations(source_event_id),
    metric_id VARCHAR2(255 CHAR) NOT NULL REFERENCES native_stat_metrics(metric_id),
    value NUMBER NOT NULL CHECK (value>=0 AND value<=9007199254740991),
    CONSTRAINT native_stat_values_pk PRIMARY KEY(source_event_id,metric_id)
)
/
CREATE INDEX native_stat_values_metric ON native_stat_values(metric_id,source_event_id)
/
CREATE TRIGGER native_stat_observation_source BEFORE INSERT ON native_stat_observations FOR EACH ROW
DECLARE valid_count NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid_count FROM events e WHERE e.id=:NEW.source_event_id
      AND e.event_type='kernel.native_stats.recorded' AND e.source='kernel.native_stats'
      AND JSON_VALUE(e.payload_json,'$.schema_version.numberOnly()' RETURNING NUMBER)=1
      AND DBMS_LOB.COMPARE(JSON_VALUE(e.payload_json,'$.invocation_id.stringOnly()' RETURNING CLOB),
                          :NEW.invocation_id)=0;
    IF valid_count<>1 THEN
        RAISE_APPLICATION_ERROR(-20032,'Native statistic observation requires its source event');
    END IF;
END;
/
CREATE TRIGGER native_stat_value_source BEFORE INSERT ON native_stat_values FOR EACH ROW
DECLARE valid_count NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid_count FROM events e
    JOIN native_stat_metrics d ON d.metric_id=:NEW.metric_id
    WHERE e.id=:NEW.source_event_id AND d.numeric_kind='integer' AND :NEW.value=TRUNC(:NEW.value)
      AND CASE :NEW.metric_id
        WHEN 'ai.tokens.input' THEN JSON_VALUE(e.payload_json,'$.metrics."ai.tokens.input".numberOnly()' RETURNING NUMBER)
        WHEN 'ai.tokens.output' THEN JSON_VALUE(e.payload_json,'$.metrics."ai.tokens.output".numberOnly()' RETURNING NUMBER)
      END=:NEW.value
      AND REGEXP_LIKE(CASE :NEW.metric_id
        WHEN 'ai.tokens.input' THEN JSON_VALUE(e.payload_json,'$.metrics."ai.tokens.input"' RETURNING VARCHAR2(128))
        WHEN 'ai.tokens.output' THEN JSON_VALUE(e.payload_json,'$.metrics."ai.tokens.output"' RETURNING VARCHAR2(128))
      END,'^(0|[1-9][0-9]*)$','c');
    IF valid_count<>1 THEN
        RAISE_APPLICATION_ERROR(-20032,'Native statistic value differs from its source event');
    END IF;
END;
/
CREATE TRIGGER native_stat_observation_immutable BEFORE UPDATE ON native_stat_observations
BEGIN
    RAISE_APPLICATION_ERROR(-20032,'Rebuild native statistics from their source events');
END;
/
CREATE TRIGGER native_stat_value_immutable BEFORE UPDATE ON native_stat_values
BEGIN
    RAISE_APPLICATION_ERROR(-20032,'Rebuild native statistics from their source events');
END;
/
-- Oracle-only, non-canonical mutation clock. Runtime roles may read, never write it.
CREATE TABLE oracle_storage_changes (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    revision NUMBER(38) NOT NULL CHECK (revision>=0)
) ROWDEPENDENCIES
/
INSERT INTO oracle_storage_changes(singleton,revision) VALUES (1,0)
/
