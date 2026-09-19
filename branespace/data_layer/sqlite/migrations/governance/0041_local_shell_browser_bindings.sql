-- Event-backed public-key bindings for durable installed Web Shell profiles.

CREATE TABLE local_shell_browser_bindings (
    binding_id TEXT NOT NULL PRIMARY KEY CHECK (
        length(binding_id) = 36
        AND binding_id = lower(binding_id)
        AND binding_id NOT GLOB '*[^0-9a-f-]*'
        AND length(replace(binding_id, '-', '')) = 32
        AND substr(binding_id, 9, 1) = '-'
        AND substr(binding_id, 14, 1) = '-'
        AND substr(binding_id, 19, 1) = '-'
        AND substr(binding_id, 24, 1) = '-'
        AND substr(binding_id, 20, 1) IN ('8', '9', 'a', 'b')
    ),
    binding_brane_id TEXT NOT NULL UNIQUE CHECK (
        length(binding_brane_id) = 36
        AND binding_brane_id = lower(binding_brane_id)
        AND binding_brane_id NOT GLOB '*[^0-9a-f-]*'
        AND length(replace(binding_brane_id, '-', '')) = 32
        AND substr(binding_brane_id, 9, 1) = '-'
        AND substr(binding_brane_id, 14, 1) = '-'
        AND substr(binding_brane_id, 19, 1) = '-'
        AND substr(binding_brane_id, 24, 1) = '-'
        AND substr(binding_brane_id, 20, 1) IN ('8', '9', 'a', 'b')
    ) REFERENCES branes(id),
    installation_id TEXT NOT NULL CHECK (
        length(installation_id) = 36
        AND installation_id = lower(installation_id)
        AND installation_id NOT GLOB '*[^0-9a-f-]*'
        AND length(replace(installation_id, '-', '')) = 32
        AND substr(installation_id, 9, 1) = '-'
        AND substr(installation_id, 14, 1) = '-'
        AND substr(installation_id, 19, 1) = '-'
        AND substr(installation_id, 24, 1) = '-'
        AND substr(installation_id, 20, 1) IN ('8', '9', 'a', 'b')
    ),
    actor_id TEXT NOT NULL CHECK (actor_id = 'local.node.operator'),
    shell_origin TEXT NOT NULL CHECK (
        substr(shell_origin, 1, 17) = 'http://127.0.0.1:'
        AND length(substr(shell_origin, 18)) BETWEEN 1 AND 5
        AND substr(shell_origin, 18) NOT GLOB '*[^0-9]*'
        AND CAST(substr(shell_origin, 18) AS INTEGER) BETWEEN 1 AND 65535
        AND CAST(CAST(substr(shell_origin, 18) AS INTEGER) AS TEXT) = substr(shell_origin, 18)
    ),
    credential_schema TEXT NOT NULL CHECK (
        credential_schema = 'shell.browser_binding_credential.ecdsa_p256.v2'
    ),
    public_spki_base64url TEXT NOT NULL CHECK (
        length(public_spki_base64url) = 122
        AND public_spki_base64url NOT GLOB '*[^A-Za-z0-9_-]*'
    ),
    registration_request_id TEXT NOT NULL UNIQUE CHECK (
        length(registration_request_id) = 36
        AND registration_request_id = lower(registration_request_id)
        AND registration_request_id NOT GLOB '*[^0-9a-f-]*'
        AND length(replace(registration_request_id, '-', '')) = 32
        AND substr(registration_request_id, 9, 1) = '-'
        AND substr(registration_request_id, 14, 1) = '-'
        AND substr(registration_request_id, 19, 1) = '-'
        AND substr(registration_request_id, 24, 1) = '-'
        AND substr(registration_request_id, 20, 1) IN ('8', '9', 'a', 'b')
    ),
    registration_grant_id TEXT NOT NULL UNIQUE CHECK (
        length(registration_grant_id) = 36
        AND registration_grant_id = lower(registration_grant_id)
        AND registration_grant_id NOT GLOB '*[^0-9a-f-]*'
        AND length(replace(registration_grant_id, '-', '')) = 32
        AND substr(registration_grant_id, 9, 1) = '-'
        AND substr(registration_grant_id, 14, 1) = '-'
        AND substr(registration_grant_id, 19, 1) = '-'
        AND substr(registration_grant_id, 24, 1) = '-'
        AND substr(registration_grant_id, 20, 1) IN ('8', '9', 'a', 'b')
    ),
    registered_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    registered_at TEXT NOT NULL CHECK (
        length(registered_at) = 24
        AND registered_at = strftime('%Y-%m-%dT%H:%M:%fZ', registered_at)
    ),
    lifecycle_state TEXT NOT NULL CHECK (lifecycle_state IN ('active', 'revoked')),
    latest_lifecycle_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    revocation_request_id TEXT UNIQUE CHECK (
        revocation_request_id IS NULL OR (
            length(revocation_request_id) = 36
            AND revocation_request_id = lower(revocation_request_id)
            AND revocation_request_id NOT GLOB '*[^0-9a-f-]*'
            AND length(replace(revocation_request_id, '-', '')) = 32
            AND substr(revocation_request_id, 9, 1) = '-'
            AND substr(revocation_request_id, 14, 1) = '-'
            AND substr(revocation_request_id, 19, 1) = '-'
            AND substr(revocation_request_id, 24, 1) = '-'
            AND substr(revocation_request_id, 20, 1) IN ('8', '9', 'a', 'b')
        )
    ),
    revoked_event_id TEXT UNIQUE REFERENCES events(id),
    revocation_reason_code TEXT CHECK (
        revocation_reason_code IS NULL OR revocation_reason_code IN (
            'user_requested',
            'key_lost',
            'origin_rebound',
            'installation_replaced',
            'credential_migrated'
        )
    ),
    revoked_at TEXT CHECK (
        revoked_at IS NULL OR (
            length(revoked_at) = 24
            AND revoked_at = strftime('%Y-%m-%dT%H:%M:%fZ', revoked_at)
        )
    ),
    last_used_at TEXT CHECK (
        last_used_at IS NULL OR (
            length(last_used_at) = 24
            AND last_used_at = strftime('%Y-%m-%dT%H:%M:%fZ', last_used_at)
        )
    ),
    CHECK (
        (
            lifecycle_state = 'active'
            AND latest_lifecycle_event_id = registered_event_id
            AND revocation_request_id IS NULL
            AND revoked_event_id IS NULL
            AND revocation_reason_code IS NULL
            AND revoked_at IS NULL
        ) OR (
            lifecycle_state = 'revoked'
            AND revocation_request_id IS NOT NULL
            AND revoked_event_id IS NOT NULL
            AND latest_lifecycle_event_id = revoked_event_id
            AND revocation_reason_code IS NOT NULL
            AND revoked_at IS NOT NULL
        )
    )
);

CREATE INDEX local_shell_browser_bindings_installation_state_idx
ON local_shell_browser_bindings (installation_id, lifecycle_state);

CREATE INDEX local_shell_browser_bindings_origin_state_idx
ON local_shell_browser_bindings (installation_id, shell_origin, lifecycle_state);

CREATE TRIGGER local_shell_browser_bindings_immutable_identity
BEFORE UPDATE ON local_shell_browser_bindings
WHEN
    OLD.binding_id != NEW.binding_id
    OR OLD.binding_brane_id != NEW.binding_brane_id
    OR OLD.installation_id != NEW.installation_id
    OR OLD.actor_id != NEW.actor_id
    OR OLD.shell_origin != NEW.shell_origin
    OR OLD.credential_schema != NEW.credential_schema
    OR OLD.public_spki_base64url != NEW.public_spki_base64url
    OR OLD.registration_request_id != NEW.registration_request_id
    OR OLD.registration_grant_id != NEW.registration_grant_id
    OR OLD.registered_event_id != NEW.registered_event_id
    OR OLD.registered_at != NEW.registered_at
BEGIN
    SELECT RAISE(ABORT, 'local Shell browser binding identity is immutable');
END;

CREATE TRIGGER local_shell_browser_bindings_terminal_revocation
BEFORE UPDATE ON local_shell_browser_bindings
WHEN OLD.lifecycle_state = 'revoked'
BEGIN
    SELECT RAISE(ABORT, 'local Shell browser binding revocation is terminal');
END;
