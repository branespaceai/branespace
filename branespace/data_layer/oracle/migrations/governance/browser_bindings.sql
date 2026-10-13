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
