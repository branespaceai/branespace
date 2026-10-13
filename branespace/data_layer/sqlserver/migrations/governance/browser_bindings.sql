CREATE TABLE local_shell_browser_bindings (
    binding_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (REGEXP_LIKE(binding_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    binding_brane_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (REGEXP_LIKE(binding_brane_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    installation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(installation_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    actor_id nvarchar(19) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (actor_id='local.node.operator'),
    shell_origin nvarchar(22) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        REGEXP_LIKE(shell_origin,'^http://127[.]0[.]0[.]1:[1-9][0-9]{0,4}$','c')
        AND CASE WHEN REGEXP_LIKE(SUBSTRING(shell_origin,18,2147483647),'^[0-9]{1,5}$','c') THEN TRY_CONVERT(bigint,SUBSTRING(shell_origin,18,2147483647)) END BETWEEN 1 AND 65535),
    credential_schema nvarchar(46) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (credential_schema='shell.browser_binding_credential.ecdsa_p256.v2'),
    public_spki_base64url nvarchar(122) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (REGEXP_LIKE(public_spki_base64url,'^[A-Za-z0-9_-]{122}$','c')),
    registration_request_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (REGEXP_LIKE(registration_request_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    registration_grant_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (REGEXP_LIKE(registration_grant_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    registered_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    registered_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(registered_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')),
    lifecycle_state nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (lifecycle_state IN ('active','revoked')),
    latest_lifecycle_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revocation_request_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (REGEXP_LIKE(revocation_request_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    revoked_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
    revocation_reason_code nvarchar(21) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (revocation_reason_code IN (
        'user_requested','key_lost','origin_rebound','installation_replaced','credential_migrated')),
    revoked_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (REGEXP_LIKE(revoked_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')),
    last_used_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (REGEXP_LIKE(last_used_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')),
    CHECK ((lifecycle_state='active' AND latest_lifecycle_event_id=registered_event_id
        AND revocation_request_id IS NULL AND revoked_event_id IS NULL
        AND revocation_reason_code IS NULL AND revoked_at IS NULL)
        OR (lifecycle_state='revoked' AND revocation_request_id IS NOT NULL
        AND revoked_event_id IS NOT NULL AND latest_lifecycle_event_id=revoked_event_id
        AND revocation_reason_code IS NOT NULL AND revoked_at IS NOT NULL)),
    FOREIGN KEY (binding_brane_id) REFERENCES branes(id),
    FOREIGN KEY (registered_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_lifecycle_event_id) REFERENCES events(id),
    FOREIGN KEY (revoked_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(binding_brane_id)<=72)
)
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u1 ON local_shell_browser_bindings(binding_brane_id)
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u2 ON local_shell_browser_bindings(registration_request_id)
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u3 ON local_shell_browser_bindings(registration_grant_id)
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u4 ON local_shell_browser_bindings(registered_event_id)
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u5 ON local_shell_browser_bindings(latest_lifecycle_event_id)
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u6 ON local_shell_browser_bindings(revocation_request_id) WHERE revocation_request_id IS NOT NULL
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u7 ON local_shell_browser_bindings(revoked_event_id) WHERE revoked_event_id IS NOT NULL
/
CREATE INDEX shell_bindings_installation ON local_shell_browser_bindings (installation_id,
    lifecycle_state)
/
CREATE INDEX shell_bindings_origin ON local_shell_browser_bindings (installation_id,
    shell_origin,
    lifecycle_state)
/
