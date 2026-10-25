-- Fresh-install baseline: governance.
-- Definitions preserve the completed private pre-release schema.

CREATE TABLE connection_defaults (
    connection_type_id TEXT PRIMARY KEY CHECK (
        typeof(connection_type_id) = 'text'
        AND length(connection_type_id) > 0
        AND connection_type_id = trim(connection_type_id)
    ),
    connection_id TEXT NOT NULL REFERENCES connections(connection_id),
    set_at TEXT NOT NULL CHECK (
        typeof(set_at) = 'text'
        AND length(set_at) > 0
        AND set_at = trim(set_at)
        AND set_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    )
);

CREATE TABLE connections (
    connection_id TEXT PRIMARY KEY CHECK (
        typeof(connection_id) = 'text'
        AND length(connection_id) = 37
        AND substr(connection_id, 1, 5) = 'conn_'
        AND substr(connection_id, 6) NOT GLOB '*[^0123456789abcdef]*'
    ),
    display_name TEXT NOT NULL CHECK (
        typeof(display_name) = 'text'
        AND length(display_name) > 0
        AND display_name = trim(display_name)
    ),
    connection_type_id TEXT NOT NULL CHECK (
        typeof(connection_type_id) = 'text'
        AND length(connection_type_id) > 0
        AND connection_type_id = trim(connection_type_id)
    ),
    declaring_plugin_id TEXT NOT NULL CHECK (
        typeof(declaring_plugin_id) = 'text'
        AND length(declaring_plugin_id) > 0
        AND declaring_plugin_id = trim(declaring_plugin_id)
    ),
    connection_type_digest TEXT NOT NULL CHECK (
        typeof(connection_type_digest) = 'text'
        AND length(connection_type_digest) = 71
        AND substr(connection_type_digest, 1, 7) = 'sha256:'
        AND substr(connection_type_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    status TEXT NOT NULL CHECK (status IN ('active', 'disabled', 'deleted')),
    settings_json TEXT NOT NULL CHECK (
        typeof(settings_json) = 'text'
        AND CASE
            WHEN json_valid(settings_json)
            THEN json_type(settings_json) = 'object'
            ELSE 0
        END
    ),
    secret_refs_json TEXT NOT NULL CHECK (
        typeof(secret_refs_json) = 'text'
        AND CASE
            WHEN json_valid(secret_refs_json)
            THEN json_type(secret_refs_json) = 'object'
            ELSE 0
        END
    ),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND length(created_at) > 0
        AND created_at = trim(created_at)
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    updated_at TEXT NOT NULL CHECK (
        typeof(updated_at) = 'text'
        AND length(updated_at) > 0
        AND updated_at = trim(updated_at)
        AND updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    disabled_at TEXT CHECK (
        disabled_at IS NULL
        OR (
            typeof(disabled_at) = 'text'
            AND length(disabled_at) > 0
            AND disabled_at = trim(disabled_at)
            AND disabled_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
        )
    ),
    deleted_at TEXT CHECK (
        deleted_at IS NULL
        OR (
            typeof(deleted_at) = 'text'
            AND length(deleted_at) > 0
            AND deleted_at = trim(deleted_at)
            AND deleted_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
        )
    ),
    CHECK (updated_at >= created_at),
    CHECK (disabled_at IS NULL OR disabled_at >= created_at),
    CHECK (disabled_at IS NULL OR updated_at >= disabled_at),
    CHECK (deleted_at IS NULL OR deleted_at >= created_at),
    CHECK (deleted_at IS NULL OR updated_at >= deleted_at)
);

CREATE INDEX connections_type_status_idx
ON connections (connection_type_id, status);

CREATE TRIGGER connections_lifecycle_insert_check
BEFORE INSERT ON connections
WHEN (
    NEW.status = 'active'
    AND (NEW.disabled_at IS NOT NULL OR NEW.deleted_at IS NOT NULL)
) OR (
    NEW.status = 'disabled'
    AND (NEW.disabled_at IS NULL OR NEW.deleted_at IS NOT NULL)
) OR (
    NEW.status = 'deleted'
    AND NEW.deleted_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid connection lifecycle state');
END;

CREATE TRIGGER connections_lifecycle_update_check
BEFORE UPDATE ON connections
WHEN (
    NEW.status = 'active'
    AND (NEW.disabled_at IS NOT NULL OR NEW.deleted_at IS NOT NULL)
) OR (
    NEW.status = 'disabled'
    AND (NEW.disabled_at IS NULL OR NEW.deleted_at IS NOT NULL)
) OR (
    NEW.status = 'deleted'
    AND NEW.deleted_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid connection lifecycle state');
END;

CREATE TABLE enrolled_node_credentials (
    credential_id TEXT PRIMARY KEY,
    verifier_digest TEXT NOT NULL UNIQUE CHECK (length(verifier_digest) = 64),
    node_id TEXT NOT NULL REFERENCES branes(id),
    purpose TEXT NOT NULL CHECK (purpose IN ('new_work', 'prior_attempt_evidence')),
    source_event_id TEXT NOT NULL REFERENCES events(id)
);

CREATE TABLE enrolled_nodes (
    node_id TEXT PRIMARY KEY REFERENCES branes(id),
    ownership_relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id),
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    context_id TEXT COLLATE BINARY NOT NULL,
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    credential_id TEXT NOT NULL UNIQUE,
    verifier_digest TEXT NOT NULL CHECK (length(verifier_digest) = 64),
    state TEXT NOT NULL CHECK (state IN ('active', 'revoked')),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    enrollment_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    FOREIGN KEY (context_id, principal_id) REFERENCES managed_memberships(context_id, principal_id)
);

CREATE TABLE external_authorization_registration_slots (
    slot_digest TEXT PRIMARY KEY,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    registration_id TEXT,
    record_digest TEXT,
    last_event_id TEXT NOT NULL REFERENCES events(id),
    CHECK ((registration_id IS NULL AND record_digest IS NULL)
        OR (registration_id IS NOT NULL AND record_digest IS NOT NULL))
);

CREATE TABLE local_identity_bindings (
    local_binding TEXT PRIMARY KEY NOT NULL CHECK (local_binding = 'local.node.operator'),
    principal_id TEXT NOT NULL UNIQUE REFERENCES branes(id),
    private_space_id TEXT NOT NULL UNIQUE REFERENCES branes(id),
    ownership_relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id),
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    CHECK (principal_id <> private_space_id)
);

CREATE TABLE local_managed_contexts (
    context_id TEXT PRIMARY KEY REFERENCES branes(id),
    ownership_relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id),
    local_principal_id TEXT NOT NULL REFERENCES branes(id),
    configuration_digest TEXT NOT NULL CHECK (length(configuration_digest) = 64),
    service_origin TEXT COLLATE BINARY NOT NULL,
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    remote_context_id TEXT COLLATE BINARY NOT NULL,
    issuer TEXT COLLATE BINARY NOT NULL,
    discovery_url TEXT COLLATE BINARY NOT NULL,
    client_id TEXT COLLATE BINARY NOT NULL,
    redirect_uri TEXT COLLATE BINARY NOT NULL,
    signing_algorithm TEXT NOT NULL,
    resource TEXT COLLATE BINARY NOT NULL,
    issuer_ca_file TEXT,
    service_ca_file TEXT,
    remote_principal_id TEXT NOT NULL,
    remote_private_space_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('active', 'left')),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    joined_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    UNIQUE (local_principal_id, configuration_digest, remote_principal_id, remote_private_space_id)
);

CREATE TABLE local_node_bindings (
    binding_id TEXT PRIMARY KEY REFERENCES branes(id),
    context_id TEXT NOT NULL UNIQUE REFERENCES local_managed_contexts(context_id),
    local_principal_id TEXT NOT NULL REFERENCES branes(id),
    credential_id TEXT NOT NULL UNIQUE,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    prepared_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT NOT NULL REFERENCES events(id)
);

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

CREATE TABLE managed_identity_bindings (
    context_id TEXT COLLATE BINARY NOT NULL,
    issuer TEXT COLLATE BINARY NOT NULL,
    subject TEXT COLLATE BINARY NOT NULL,
    principal_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    PRIMARY KEY (context_id, issuer, subject),
    FOREIGN KEY (context_id, principal_id)
        REFERENCES managed_memberships(context_id, principal_id)
);

CREATE TABLE managed_input_attachments (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 8),
    artifact_version_id TEXT NOT NULL,
    display_name TEXT NOT NULL CHECK (length(CAST(display_name AS BLOB)) BETWEEN 1 AND 255),
    media_type TEXT NOT NULL CHECK (length(CAST(media_type AS BLOB)) BETWEEN 1 AND 127),
    PRIMARY KEY (object_id,position),
    UNIQUE (object_id,artifact_version_id),
    FOREIGN KEY (object_id) REFERENCES managed_input_commands(object_id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_version_id) REFERENCES captured_artifact_versions(artifact_version_id)
);

CREATE INDEX managed_input_attachments_artifact_version_id_idx ON managed_input_attachments(artifact_version_id);

CREATE TABLE managed_input_commands (
    object_id TEXT PRIMARY KEY NOT NULL,
    profile_revision TEXT NOT NULL,
    recipient_digest TEXT,
    CHECK (recipient_digest IS NULL OR (length(recipient_digest)=71 AND substr(recipient_digest,1,7)='sha256:' AND substr(recipient_digest,8) NOT GLOB '*[^0-9a-f]*')),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_model_profile_revisions(revision)
);

CREATE INDEX managed_input_commands_profile_revision_idx ON managed_input_commands(profile_revision);

CREATE TABLE managed_input_text_blocks (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 64),
    block_text TEXT NOT NULL,
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES managed_input_commands(object_id) ON DELETE CASCADE,
    CHECK (length(CAST(block_text AS BLOB)) BETWEEN 1 AND 16384)
);

CREATE TABLE managed_memberships (
    context_id TEXT COLLATE BINARY NOT NULL,
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    ownership_relation_id TEXT NOT NULL REFERENCES relations(id),
    binding_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    state TEXT NOT NULL CHECK (state IN ('active', 'revoked')),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    PRIMARY KEY (context_id, principal_id),
    UNIQUE (private_space_id),
    CHECK (principal_id <> private_space_id)
);

CREATE TABLE managed_pending_input_origins (
    input_id TEXT PRIMARY KEY REFERENCES conversation_pending_inputs(input_id),
    session_id TEXT NOT NULL REFERENCES branes(id),
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    context_id TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    node_id TEXT NOT NULL REFERENCES branes(id),
    enrollment_event_id TEXT NOT NULL REFERENCES events(id),
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id)
);

CREATE INDEX managed_pending_origins_session ON managed_pending_input_origins(session_id, input_id);

CREATE TABLE origin_attempt_custody (
    custody_id TEXT PRIMARY KEY REFERENCES branes(id),
    context_id TEXT NOT NULL REFERENCES local_managed_contexts(context_id),
    local_principal_id TEXT NOT NULL REFERENCES branes(id),
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    custody_state TEXT NOT NULL CHECK (custody_state IN ('unresolved', 'settled', 'disposed')),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    prepared_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    UNIQUE (store_id, history_id, node_id, operation_id, attempt_id)
);

CREATE TABLE permission_grants (
    caller_plugin_id TEXT NOT NULL CHECK (
        length(trim(caller_plugin_id)) > 0
        AND caller_plugin_id = trim(caller_plugin_id)
    ),
    capability_name TEXT NOT NULL CHECK (
        length(trim(capability_name)) > 0
        AND capability_name = trim(capability_name)
    ),
    risk_class TEXT NOT NULL CHECK (
        risk_class IN (
            'low',
            'medium',
            'high',
            'critical',
            'physical.observe',
            'physical.simulate',
            'physical.actuate',
            'physical.emergency_stop'
        )
    ),
    granted_by TEXT CHECK (
        granted_by IS NULL
        OR (
            typeof(granted_by) = 'text'
            AND length(granted_by) > 0
            AND granted_by = trim(granted_by)
        )
    ),
    granted_at TEXT NOT NULL CHECK (
        length(trim(granted_at)) > 0
        AND granted_at = trim(granted_at)
    )
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')), status TEXT NOT NULL
    DEFAULT 'active'
    CHECK (status IN ('active', 'revoked')), revoked_by TEXT CHECK (
    revoked_by IS NULL
    OR (
        typeof(revoked_by) = 'text'
        AND length(revoked_by) > 0
        AND revoked_by = trim(revoked_by)
    )
), revoked_at TEXT CHECK (
    revoked_at IS NULL
    OR (
        typeof(revoked_at) = 'text'
        AND length(revoked_at) > 0
        AND revoked_at = trim(revoked_at)
    )
),
    PRIMARY KEY (caller_plugin_id, capability_name, risk_class)
);

CREATE INDEX permission_grants_capability_idx
ON permission_grants (capability_name, risk_class);

CREATE INDEX permission_grants_status_idx
ON permission_grants (status, capability_name, risk_class);

CREATE TRIGGER permission_grants_lifecycle_insert_check
BEFORE INSERT ON permission_grants
WHEN (
    NEW.status = 'active'
    AND (NEW.revoked_by IS NOT NULL OR NEW.revoked_at IS NOT NULL)
) OR (
    NEW.status = 'revoked'
    AND NEW.revoked_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid permission grant lifecycle state');
END;

CREATE TRIGGER permission_grants_lifecycle_update_check
BEFORE UPDATE ON permission_grants
WHEN (
    NEW.status = 'active'
    AND (NEW.revoked_by IS NOT NULL OR NEW.revoked_at IS NOT NULL)
) OR (
    NEW.status = 'revoked'
    AND NEW.revoked_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid permission grant lifecycle state');
END;

CREATE TABLE resource_ownerships (
    resource_id TEXT NOT NULL PRIMARY KEY REFERENCES branes(id),
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    ownership_relation_id TEXT NOT NULL UNIQUE REFERENCES relations(id),
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    CHECK (resource_id <> principal_id AND resource_id <> private_space_id),
    CHECK (principal_id <> private_space_id)
);

CREATE INDEX resource_ownerships_scope_idx
ON resource_ownerships (principal_id, private_space_id, resource_id);

CREATE TABLE scoped_permission_grants (
    caller_plugin_id TEXT NOT NULL CHECK (
        typeof(caller_plugin_id) = 'text'
        AND length(trim(caller_plugin_id)) > 0
        AND caller_plugin_id = trim(caller_plugin_id)
    ),
    capability_name TEXT NOT NULL CHECK (
        typeof(capability_name) = 'text'
        AND length(trim(capability_name)) > 0
        AND capability_name = trim(capability_name)
    ),
    risk_class TEXT NOT NULL CHECK (
        risk_class IN (
            'low',
            'medium',
            'high',
            'critical',
            'physical.observe',
            'physical.simulate',
            'physical.actuate',
            'physical.emergency_stop'
        )
    ),
    authority_scope_schema_id TEXT NOT NULL CHECK (
        typeof(authority_scope_schema_id) = 'text'
        AND length(trim(authority_scope_schema_id)) > 0
        AND authority_scope_schema_id = trim(authority_scope_schema_id)
    ),
    authority_scope_json TEXT NOT NULL CHECK (
        typeof(authority_scope_json) = 'text'
        AND CASE
            WHEN json_valid(authority_scope_json)
            THEN json_type(authority_scope_json) = 'object'
            ELSE 0
        END
    ),
    authority_scope_digest TEXT NOT NULL CHECK (
        typeof(authority_scope_digest) = 'text'
        AND length(authority_scope_digest) = 71
        AND substr(authority_scope_digest, 1, 7) = 'sha256:'
        AND substr(authority_scope_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    granted_by TEXT CHECK (
        granted_by IS NULL
        OR (
            typeof(granted_by) = 'text'
            AND length(granted_by) > 0
            AND granted_by = trim(granted_by)
        )
    ),
    granted_at TEXT NOT NULL CHECK (
        typeof(granted_at) = 'text'
        AND length(trim(granted_at)) > 0
        AND granted_at = trim(granted_at)
    )
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    status TEXT NOT NULL
        DEFAULT 'active'
        CHECK (status IN ('active', 'revoked')),
    revoked_by TEXT CHECK (
        revoked_by IS NULL
        OR (
            typeof(revoked_by) = 'text'
            AND length(revoked_by) > 0
            AND revoked_by = trim(revoked_by)
        )
    ),
    revoked_at TEXT CHECK (
        revoked_at IS NULL
        OR (
            typeof(revoked_at) = 'text'
            AND length(trim(revoked_at)) > 0
            AND revoked_at = trim(revoked_at)
        )
    ),
    PRIMARY KEY (
        caller_plugin_id,
        capability_name,
        risk_class,
        authority_scope_schema_id,
        authority_scope_digest
    )
);

CREATE INDEX scoped_permission_grants_status_idx
ON scoped_permission_grants (
    status,
    capability_name,
    risk_class,
    authority_scope_schema_id,
    authority_scope_digest
);

CREATE TRIGGER scoped_permission_grants_lifecycle_insert_check
BEFORE INSERT ON scoped_permission_grants
WHEN (
    NEW.status = 'active'
    AND (NEW.revoked_by IS NOT NULL OR NEW.revoked_at IS NOT NULL)
) OR (
    NEW.status = 'revoked'
    AND NEW.revoked_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid scoped permission grant lifecycle state');
END;

CREATE TRIGGER scoped_permission_grants_lifecycle_update_check
BEFORE UPDATE ON scoped_permission_grants
WHEN (
    NEW.status = 'active'
    AND (NEW.revoked_by IS NOT NULL OR NEW.revoked_at IS NOT NULL)
) OR (
    NEW.status = 'revoked'
    AND NEW.revoked_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid scoped permission grant lifecycle state');
END;

CREATE TABLE settings (
    scope_type TEXT NOT NULL CHECK (
        length(trim(scope_type)) > 0
        AND scope_type = trim(scope_type)
    ),
    scope_id TEXT NOT NULL CHECK (length(trim(scope_id)) > 0 AND scope_id = trim(scope_id)),
    key TEXT NOT NULL CHECK (length(trim(key)) > 0 AND key = trim(key)),
    value_json TEXT NOT NULL CHECK (json_valid(value_json)),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0 AND updated_at = trim(updated_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (scope_type, scope_id, key)
);

CREATE INDEX settings_scope_idx ON settings(scope_type, scope_id);

CREATE TRIGGER settings_memory_revectorization_cutover_delete_guard
BEFORE DELETE ON settings
WHEN OLD.scope_type = 'plugin'
    AND OLD.key = 'kernel.plugin_settings.document.v1'
    AND EXISTS (
        SELECT 1
        FROM memory_revectorization_job_authorizations
        WHERE provider_plugin_id = OLD.scope_id
            AND state = 'cutover_reserved'
    )
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization cutover reserves plugin settings');
END;

CREATE TRIGGER settings_memory_revectorization_cutover_insert_guard
BEFORE INSERT ON settings
WHEN NEW.scope_type = 'plugin'
    AND NEW.key = 'kernel.plugin_settings.document.v1'
    AND EXISTS (
        SELECT 1
        FROM memory_revectorization_job_authorizations
        WHERE provider_plugin_id = NEW.scope_id
            AND state = 'cutover_reserved'
    )
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization cutover reserves plugin settings');
END;

CREATE TRIGGER settings_memory_revectorization_cutover_update_guard
BEFORE UPDATE OF scope_type, scope_id, key, value_json ON settings
WHEN (
    (
        OLD.scope_type = 'plugin'
        AND OLD.key = 'kernel.plugin_settings.document.v1'
        AND EXISTS (
            SELECT 1
            FROM memory_revectorization_job_authorizations
            WHERE provider_plugin_id = OLD.scope_id
                AND state = 'cutover_reserved'
        )
    ) OR (
        NEW.scope_type = 'plugin'
        AND NEW.key = 'kernel.plugin_settings.document.v1'
        AND EXISTS (
            SELECT 1
            FROM memory_revectorization_job_authorizations
            WHERE provider_plugin_id = NEW.scope_id
                AND state = 'cutover_reserved'
        )
    )
)
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization cutover reserves plugin settings');
END;

