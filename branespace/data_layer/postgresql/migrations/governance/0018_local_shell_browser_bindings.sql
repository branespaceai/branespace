-- Canonical local Shell public-key binding projection; no bearer or proof storage.
CREATE TABLE local_shell_browser_bindings (
    binding_id TEXT COLLATE "C" NOT NULL PRIMARY KEY
        CHECK (binding_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    binding_brane_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES branes(id)
        CHECK (binding_brane_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    installation_id TEXT COLLATE "C" NOT NULL
        CHECK (installation_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    actor_id TEXT COLLATE "C" NOT NULL CHECK (actor_id = 'local.node.operator'),
    shell_origin TEXT COLLATE "C" NOT NULL CHECK (
        shell_origin ~ '^http://127\.0\.0\.1:[1-9][0-9]{0,4}$'
        AND CASE WHEN shell_origin ~ '^http://127\.0\.0\.1:[1-9][0-9]{0,4}$'
            THEN substring(shell_origin FROM 18)::integer BETWEEN 1 AND 65535 ELSE false END
    ),
    credential_schema TEXT COLLATE "C" NOT NULL CHECK (
        credential_schema = 'shell.browser_binding_credential.ecdsa_p256.v2'
    ),
    public_spki_base64url TEXT COLLATE "C" NOT NULL CHECK (
        public_spki_base64url ~ '^[A-Za-z0-9_-]{122}$'
    ),
    registration_request_id TEXT COLLATE "C" NOT NULL UNIQUE
        CHECK (registration_request_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    registration_grant_id TEXT COLLATE "C" NOT NULL UNIQUE
        CHECK (registration_grant_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    registered_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    registered_at TEXT COLLATE "C" NOT NULL CHECK (
        registered_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
    ),
    lifecycle_state TEXT COLLATE "C" NOT NULL CHECK (lifecycle_state IN ('active', 'revoked')),
    latest_lifecycle_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    revocation_request_id TEXT COLLATE "C" UNIQUE
        CHECK (revocation_request_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    revoked_event_id TEXT COLLATE "C" UNIQUE REFERENCES events(id),
    revocation_reason_code TEXT COLLATE "C" CHECK (revocation_reason_code IN (
        'user_requested', 'key_lost', 'origin_rebound', 'installation_replaced', 'credential_migrated'
    )),
    revoked_at TEXT COLLATE "C" CHECK (
        revoked_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
    ),
    last_used_at TEXT COLLATE "C" CHECK (
        last_used_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
    ),
    CHECK (
        (lifecycle_state = 'active'
            AND latest_lifecycle_event_id = registered_event_id
            AND revocation_request_id IS NULL AND revoked_event_id IS NULL
            AND revocation_reason_code IS NULL AND revoked_at IS NULL)
        OR (lifecycle_state = 'revoked'
            AND revocation_request_id IS NOT NULL AND revoked_event_id IS NOT NULL
            AND latest_lifecycle_event_id = revoked_event_id
            AND revocation_reason_code IS NOT NULL AND revoked_at IS NOT NULL)
    )
);

CREATE INDEX local_shell_browser_bindings_installation_state_idx
    ON local_shell_browser_bindings (installation_id, lifecycle_state);
CREATE INDEX local_shell_browser_bindings_origin_state_idx
    ON local_shell_browser_bindings (installation_id, shell_origin, lifecycle_state);

CREATE FUNCTION protect_local_shell_browser_binding() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.lifecycle_state = 'revoked' THEN
        RAISE EXCEPTION 'local Shell browser binding revocation is terminal';
    END IF;
    IF ROW(OLD.binding_id, OLD.binding_brane_id, OLD.installation_id, OLD.actor_id,
           OLD.shell_origin, OLD.credential_schema, OLD.public_spki_base64url,
           OLD.registration_request_id, OLD.registration_grant_id,
           OLD.registered_event_id, OLD.registered_at)
        IS DISTINCT FROM
       ROW(NEW.binding_id, NEW.binding_brane_id, NEW.installation_id, NEW.actor_id,
           NEW.shell_origin, NEW.credential_schema, NEW.public_spki_base64url,
           NEW.registration_request_id, NEW.registration_grant_id,
           NEW.registered_event_id, NEW.registered_at) THEN
        RAISE EXCEPTION 'local Shell browser binding identity is immutable';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER local_shell_browser_bindings_immutable_lifecycle
    BEFORE UPDATE ON local_shell_browser_bindings
    FOR EACH ROW EXECUTE FUNCTION protect_local_shell_browser_binding();

-- Indexed canonical lifecycle lookups keep ordinary authority reads target-scoped.

CREATE INDEX shell_binding_registered_binding_id_idx ON events (((payload_json::jsonb->>'binding_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_binding_brane_id_idx ON events (((payload_json::jsonb->>'binding_brane_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_registration_request_id_idx ON events (((payload_json::jsonb->>'registration_request_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_registration_grant_id_idx ON events (((payload_json::jsonb->>'registration_grant_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_installation_id_idx ON events (((payload_json::jsonb->>'installation_id') COLLATE "C"), created_at DESC, ((payload_json::jsonb->>'binding_id') COLLATE "C"))
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_revoked_binding_id_idx ON events (((payload_json::jsonb->>'binding_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.revoked.v1';

CREATE INDEX shell_binding_revoked_revocation_request_id_idx ON events (((payload_json::jsonb->>'revocation_request_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.revoked.v1';
