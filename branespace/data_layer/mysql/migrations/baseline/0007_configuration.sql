-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE plugin_registry_sources (
    source_id VARCHAR(48) PRIMARY KEY CHECK (REGEXP_LIKE(source_id,'^registry_source_[0-9a-f]{32}$','c')),
    kind VARCHAR(8) NOT NULL CHECK (kind IN ('official', 'custom')),
    registry_id VARCHAR(255) NOT NULL CHECK (
        OCTET_LENGTH(registry_id) BETWEEN 1 AND 255 AND registry_id = TRIM(registry_id)
    ),
    display_name VARCHAR(128) NOT NULL CHECK (
        OCTET_LENGTH(display_name) BETWEEN 1 AND 128 AND display_name = TRIM(display_name)
    ),
    base_url VARCHAR(2048) NOT NULL CHECK (
        OCTET_LENGTH(base_url) BETWEEN 1 AND 2048 AND base_url = TRIM(base_url)
        AND SUBSTR(base_url,-1) <> '/'
    ),
    api_base_url VARCHAR(2048) NOT NULL CHECK (
        OCTET_LENGTH(api_base_url) BETWEEN 1 AND 2048 AND api_base_url = TRIM(api_base_url)
        AND SUBSTR(api_base_url,-1) <> '/'
    ),
    protocol_version VARCHAR(3) NOT NULL CHECK (protocol_version = '1.0'),
    anonymous_access TINYINT NOT NULL CHECK (anonymous_access=1),
    enabled TINYINT NOT NULL CHECK (enabled IN (0,1)),
    priority BIGINT NOT NULL CHECK (priority BETWEEN 0 AND 1000),
    allow_insecure_http TINYINT NOT NULL CHECK (allow_insecure_http IN (0,1)),
    identity_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(identity_digest,'^sha256:[0-9a-f]{64}$','c')),
    revision VARCHAR(36) NOT NULL UNIQUE CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    status VARCHAR(21) NOT NULL CHECK (status IN ('active', 'deleted')),
    created_at VARCHAR(24) NOT NULL CHECK (
        REGEXP_LIKE(created_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[.][0-9]{3}Z$','c')
    ),
    updated_at VARCHAR(24) NOT NULL CHECK (
        REGEXP_LIKE(updated_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[.][0-9]{3}Z$','c')
    ),
    deleted_at VARCHAR(24) CHECK (
        deleted_at IS NULL
        OR REGEXP_LIKE(deleted_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[.][0-9]{3}Z$','c')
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX plugin_registry_sources_active_base_url_unique
ON plugin_registry_sources ((CAST(CASE WHEN status='active' THEN UNHEX(SHA2(base_url,256)) END AS BINARY(32))))
/
CREATE UNIQUE INDEX plugin_registry_sources_active_registry_id_unique
ON plugin_registry_sources ((CASE WHEN status='active' THEN registry_id END))
/
CREATE INDEX plugin_registry_sources_status_id_idx
ON plugin_registry_sources (status, source_id)
/
CREATE TABLE plugin_registry_source_trusted_keys (
    source_id VARCHAR(48) NOT NULL,
    key_id VARCHAR(128) NOT NULL CHECK (
        OCTET_LENGTH(key_id) BETWEEN 1 AND 128 AND key_id = TRIM(key_id)
    ),
    algorithm VARCHAR(7) NOT NULL CHECK (algorithm = 'ed25519'),
    public_key VARCHAR(683) NOT NULL CHECK (OCTET_LENGTH(public_key) BETWEEN 1 AND 683),
    fingerprint VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(fingerprint,'^sha256:[0-9a-f]{64}$','c')),
    status VARCHAR(21) NOT NULL CHECK (status IN ('active', 'retired', 'prototype-placeholder')),
    PRIMARY KEY (source_id, key_id),
    FOREIGN KEY (source_id) REFERENCES plugin_registry_sources(source_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX plugin_registry_source_trusted_keys_status_idx
ON plugin_registry_source_trusted_keys (source_id, status, key_id)
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE local_shell_browser_bindings (
    binding_id VARCHAR(36) PRIMARY KEY CHECK (REGEXP_LIKE(binding_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    binding_brane_id VARCHAR(36) NOT NULL UNIQUE
        CHECK (REGEXP_LIKE(binding_brane_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    installation_id VARCHAR(36) NOT NULL CHECK (REGEXP_LIKE(installation_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    actor_id VARCHAR(19) NOT NULL CHECK (actor_id='local.node.operator'),
    shell_origin VARCHAR(22) NOT NULL CHECK (
        REGEXP_LIKE(shell_origin,'^http://127[.]0[.]0[.]1:[1-9][0-9]{0,4}$','c')
        AND CASE WHEN REGEXP_LIKE(SUBSTR(shell_origin,18),'^[0-9]{1,5}$','c') THEN CAST(SUBSTR(shell_origin,18) AS UNSIGNED) END BETWEEN 1 AND 65535),
    credential_schema VARCHAR(46) NOT NULL
        CHECK (credential_schema='shell.browser_binding_credential.ecdsa_p256.v2'),
    public_spki_base64url VARCHAR(122) NOT NULL
        CHECK (REGEXP_LIKE(public_spki_base64url,'^[A-Za-z0-9_-]{122}$','c')),
    registration_request_id VARCHAR(36) NOT NULL UNIQUE
        CHECK (REGEXP_LIKE(registration_request_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    registration_grant_id VARCHAR(36) NOT NULL UNIQUE
        CHECK (REGEXP_LIKE(registration_grant_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    registered_event_id VARCHAR(512) NOT NULL UNIQUE,
    registered_at VARCHAR(24) NOT NULL CHECK (REGEXP_LIKE(registered_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[.][0-9]{3}Z$','c')),
    lifecycle_state VARCHAR(7) NOT NULL CHECK (lifecycle_state IN ('active','revoked')),
    latest_lifecycle_event_id VARCHAR(512) NOT NULL UNIQUE,
    revocation_request_id VARCHAR(36) UNIQUE CHECK (REGEXP_LIKE(revocation_request_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    revoked_event_id VARCHAR(512) UNIQUE,
    revocation_reason_code VARCHAR(21) CHECK (revocation_reason_code IN (
        'user_requested','key_lost','origin_rebound','installation_replaced','credential_migrated')),
    revoked_at VARCHAR(24) CHECK (REGEXP_LIKE(revoked_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[.][0-9]{3}Z$','c')),
    last_used_at VARCHAR(24) CHECK (REGEXP_LIKE(last_used_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[.][0-9]{3}Z$','c')),
    CHECK ((lifecycle_state='active' AND latest_lifecycle_event_id=registered_event_id
        AND revocation_request_id IS NULL AND revoked_event_id IS NULL
        AND revocation_reason_code IS NULL AND revoked_at IS NULL)
        OR (lifecycle_state='revoked' AND revocation_request_id IS NOT NULL
        AND revoked_event_id IS NOT NULL AND latest_lifecycle_event_id=revoked_event_id
        AND revocation_reason_code IS NOT NULL AND revoked_at IS NOT NULL)),
    FOREIGN KEY (binding_brane_id) REFERENCES branes(id),
    FOREIGN KEY (registered_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_lifecycle_event_id) REFERENCES events(id),
    FOREIGN KEY (revoked_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX shell_bindings_installation ON local_shell_browser_bindings (installation_id,
    lifecycle_state)
/
CREATE INDEX shell_bindings_origin ON local_shell_browser_bindings (installation_id,
    shell_origin,
    lifecycle_state)
/
CREATE TRIGGER shell_binding_lifecycle BEFORE UPDATE ON local_shell_browser_bindings FOR EACH ROW
BEGIN
    IF OLD.lifecycle_state='revoked' THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20031,MESSAGE_TEXT='Browser binding revocation is terminal';
    END IF;
    IF OLD.binding_id<>NEW.binding_id OR NEW.binding_id IS NULL
        OR OLD.binding_brane_id<>NEW.binding_brane_id OR NEW.binding_brane_id IS NULL
        OR OLD.installation_id<>NEW.installation_id OR NEW.installation_id IS NULL
        OR OLD.actor_id<>NEW.actor_id OR NEW.actor_id IS NULL
        OR OLD.shell_origin<>NEW.shell_origin OR NEW.shell_origin IS NULL
        OR OLD.credential_schema<>NEW.credential_schema OR NEW.credential_schema IS NULL
        OR OLD.public_spki_base64url<>NEW.public_spki_base64url OR NEW.public_spki_base64url IS NULL
        OR OLD.registration_request_id<>NEW.registration_request_id OR NEW.registration_request_id IS NULL
        OR OLD.registration_grant_id<>NEW.registration_grant_id OR NEW.registration_grant_id IS NULL
        OR OLD.registered_event_id<>NEW.registered_event_id OR NEW.registered_event_id IS NULL
        OR OLD.registered_at<>NEW.registered_at OR NEW.registered_at IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20031,MESSAGE_TEXT='Browser binding identity is immutable';
    END IF;
END
/
CREATE INDEX shell_registration_binding_id ON events ((CAST((CASE WHEN event_type='kernel.local_shell_browser_binding.registered.v1'
      THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.binding_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.binding_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.binding_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.binding_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))),
    sequence)
/
CREATE INDEX shell_registration_binding_brane_id ON events ((CAST((CASE WHEN event_type='kernel.local_shell_browser_binding.registered.v1'
      THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.binding_brane_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.binding_brane_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.binding_brane_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.binding_brane_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))),
    sequence)
/
CREATE INDEX shell_registration_registration_request_id ON events ((CAST((CASE WHEN event_type='kernel.local_shell_browser_binding.registered.v1'
      THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.registration_request_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.registration_request_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.registration_request_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.registration_request_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))),
    sequence)
/
CREATE INDEX shell_registration_registration_grant_id ON events ((CAST((CASE WHEN event_type='kernel.local_shell_browser_binding.registered.v1'
      THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.registration_grant_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.registration_grant_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.registration_grant_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.registration_grant_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))),
    sequence)
/
CREATE INDEX shell_registration_installation_id ON events ((CAST((CASE WHEN event_type='kernel.local_shell_browser_binding.registered.v1'
      THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.installation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.installation_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.installation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.installation_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))),
    sequence)
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE UNIQUE INDEX events_native_stat_invocation ON events ((CAST((CASE WHEN event_type='kernel.native_stats.recorded' AND source='kernel.native_stats'
      THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END)<=255 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END END)
    END) AS CHAR(255))))
/
CREATE TABLE native_stat_metrics (
    metric_id VARCHAR(255) PRIMARY KEY,
    label LONGTEXT NOT NULL,
    unit LONGTEXT NOT NULL,
    numeric_kind VARCHAR(7) NOT NULL CHECK (numeric_kind IN ('integer','real'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind)
VALUES('ai.tokens.input','Input tokens','tokens','integer')
/
INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind)
VALUES('ai.tokens.output','Output tokens','tokens','integer')
/
CREATE TABLE native_stat_observations (
    source_event_id VARCHAR(512) PRIMARY KEY,
    invocation_id VARCHAR(255) NOT NULL UNIQUE,
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE native_stat_values (
    source_event_id VARCHAR(512) NOT NULL,
    metric_id VARCHAR(255) NOT NULL,
    value BIGINT NOT NULL CHECK (value>=0 AND value<=9007199254740991),
    PRIMARY KEY(source_event_id,metric_id),
    FOREIGN KEY (source_event_id) REFERENCES native_stat_observations(source_event_id),
    FOREIGN KEY (metric_id) REFERENCES native_stat_metrics(metric_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX native_stat_values_metric ON native_stat_values (metric_id,
    source_event_id)
/
CREATE TRIGGER native_stat_observation_source BEFORE INSERT ON native_stat_observations FOR EACH ROW
BEGIN
DECLARE valid_count BIGINT;

    SELECT COUNT(*) INTO valid_count FROM events e WHERE e.id=NEW.source_event_id
      AND e.event_type='kernel.native_stats.recorded' AND e.source='kernel.native_stats'
      AND (JSON_VALUE(e.payload_json, '$.schema_version' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))=1
      AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END),NEW.invocation_id)=0;
    IF valid_count<>1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20032,MESSAGE_TEXT='Native statistic observation requires its source event';
    END IF;
END
/
CREATE TRIGGER native_stat_value_source BEFORE INSERT ON native_stat_values FOR EACH ROW
BEGIN
DECLARE valid_count BIGINT;

    SELECT COUNT(*) INTO valid_count FROM events e
    JOIN native_stat_metrics d ON d.metric_id=NEW.metric_id
    WHERE e.id=NEW.source_event_id AND d.numeric_kind='integer' AND NEW.value=TRUNCATE(NEW.value,0)
      AND CASE NEW.metric_id
        WHEN 'ai.tokens.input' THEN (JSON_VALUE(e.payload_json, '$.metrics."ai.tokens.input"' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))
        WHEN 'ai.tokens.output' THEN (JSON_VALUE(e.payload_json, '$.metrics."ai.tokens.output"' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))
      END=NEW.value
      AND REGEXP_LIKE(CASE NEW.metric_id
        WHEN 'ai.tokens.input' THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.input"')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.input"')) COLLATE utf8mb4_0900_bin) END)<=128 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.input"')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.input"')) COLLATE utf8mb4_0900_bin) END END)
        WHEN 'ai.tokens.output' THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.output"')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.output"')) COLLATE utf8mb4_0900_bin) END)<=128 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.output"')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.output"')) COLLATE utf8mb4_0900_bin) END END)
      END,'^(0|[1-9][0-9]*)$','c');
    IF valid_count<>1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20032,MESSAGE_TEXT='Native statistic value differs from its source event';
    END IF;
END
/
CREATE TRIGGER native_stat_observation_immutable BEFORE UPDATE ON native_stat_observations FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20032,MESSAGE_TEXT='Rebuild native statistics from their source events';
END
/
CREATE TRIGGER native_stat_value_immutable BEFORE UPDATE ON native_stat_values FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20032,MESSAGE_TEXT='Rebuild native statistics from their source events';
END
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE mysql_storage_changes (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    revision BIGINT NOT NULL CHECK (revision>=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO mysql_storage_changes(singleton,revision) VALUES (1,0)
/
-- Runtime may acquire this exact row lock without editing protected Core facts.
CREATE PROCEDURE core_acquire_writer(IN fail_if_busy BOOLEAN)
SQL SECURITY DEFINER
BEGIN
    IF fail_if_busy IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Writer admission mode is required';
    END IF;
    IF fail_if_busy THEN
        SELECT singleton FROM core_write_serialization WHERE singleton=1 FOR UPDATE NOWAIT;
    ELSE
        SELECT singleton FROM core_write_serialization WHERE singleton=1 FOR UPDATE;
    END IF;
END
/
