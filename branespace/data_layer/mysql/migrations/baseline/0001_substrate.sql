-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE core_write_serialization (
    singleton TINYINT PRIMARY KEY CHECK (singleton = 1),
    event_head BIGINT NOT NULL CHECK (event_head BETWEEN 0 AND 9223372036854775807)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO core_write_serialization VALUES (1, 0)
/
CREATE TABLE events (
    sequence BIGINT NOT NULL DEFAULT 0 PRIMARY KEY CHECK (sequence BETWEEN 1 AND 9223372036854775807),
    id VARCHAR(512) NOT NULL UNIQUE CHECK (id = TRIM(id)),
    event_type VARCHAR(512) NOT NULL CHECK (event_type = TRIM(event_type)),
    actor_id VARCHAR(512) CHECK (actor_id = TRIM(actor_id)),
    source VARCHAR(512) NOT NULL CHECK (source = TRIM(source)),
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX events_event_type_idx ON events (event_type)
/
CREATE TRIGGER events_order_insert BEFORE INSERT ON events FOR EACH ROW
BEGIN
    UPDATE core_write_serialization SET event_head = event_head + 1
        WHERE singleton = 1;
    IF ROW_COUNT() != 1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20001,MESSAGE_TEXT='Core event ordering is unavailable';
    END IF;
    SET NEW.sequence=(SELECT event_head FROM core_write_serialization WHERE singleton=1);
END
/
CREATE TRIGGER events_append_only_upd BEFORE UPDATE ON events FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20002,MESSAGE_TEXT='Events are append-only';
END
/
CREATE TRIGGER events_append_only_del BEFORE DELETE ON events FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20002,MESSAGE_TEXT='Events are append-only';
END
/
CREATE TABLE branes (
    id VARCHAR(512) PRIMARY KEY CHECK (id = TRIM(id)),
    brane_type VARCHAR(512) NOT NULL CHECK (brane_type = TRIM(brane_type)),
    source_event_id VARCHAR(512) NOT NULL,
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX branes_type_created_idx ON branes (brane_type,
    created_at)
/
CREATE TABLE relations (
    id VARCHAR(512) PRIMARY KEY,
    relation_type VARCHAR(512) NOT NULL,
    source_event_id VARCHAR(512) NOT NULL,
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    weight DOUBLE DEFAULT 1 NOT NULL CHECK (weight >= 0 AND weight <= 1.7976931348623157e308),
    schema_version BIGINT DEFAULT 1 NOT NULL CHECK (schema_version > 0),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relation_participants (
    relation_id VARCHAR(512) NOT NULL,
    position BIGINT NOT NULL CHECK (position > 0),
    role VARCHAR(512) NOT NULL,
    target_type VARCHAR(24) NOT NULL CHECK (target_type IN (
        'brane', 'event', 'job', 'run', 'move', 'object', 'plugin', 'capability', 'policy', 'device'
    )),
    target_id VARCHAR(512) NOT NULL,
    PRIMARY KEY (relation_id, position),
    UNIQUE KEY relation_participant_identity ((CAST(UNHEX(SHA2(JSON_ARRAY(relation_id,target_type,target_id),256)) AS BINARY(32)))),
    FOREIGN KEY (relation_id) REFERENCES relations(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX relation_participants_target_idx ON relation_participants (target_type,
    target_id)
/
CREATE TRIGGER relation_participant_brane_ins BEFORE INSERT ON relation_participants FOR EACH ROW
BEGIN
DECLARE present BIGINT;

    IF NEW.target_type = 'brane' THEN
        SELECT COUNT(*) INTO present FROM branes WHERE id = NEW.target_id;
        IF present != 1 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20003,MESSAGE_TEXT='Brane participant target is unavailable';
        END IF;
    END IF;
END
/
CREATE TRIGGER relation_participant_brane_upd BEFORE UPDATE ON relation_participants FOR EACH ROW
BEGIN
DECLARE present BIGINT;

    IF NEW.target_type = 'brane' THEN
        SELECT COUNT(*) INTO present FROM branes WHERE id = NEW.target_id;
        IF present != 1 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20003,MESSAGE_TEXT='Brane participant target is unavailable';
        END IF;
    END IF;
END
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE command_idempotency (
    storage_key BINARY(32) PRIMARY KEY,
    command_name LONGTEXT NOT NULL,
    command_origin LONGTEXT NOT NULL,
    authority_scope LONGTEXT NOT NULL,
    caller_plugin_id LONGTEXT,
    capability_name LONGTEXT,
    requested_provider_id LONGTEXT,
    profile_namespace VARCHAR(255),
    idempotency_key VARCHAR(128) NOT NULL,
    request_digest VARCHAR(71) NOT NULL
        CHECK (REGEXP_LIKE(request_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    state VARCHAR(11) NOT NULL CHECK (state IN ('in_progress', 'completed', 'failed')),
    selected_provider_id LONGTEXT,
    invocation_id LONGTEXT,
    trace_event_id LONGTEXT,
    trace_event_sequence BIGINT CHECK (trace_event_sequence > 0),
    failure_category VARCHAR(64),
    failure_reason VARCHAR(256),
    created_at VARCHAR(20) NOT NULL,
    updated_at VARCHAR(20) NOT NULL,
    expires_at VARCHAR(20) NOT NULL,
    CHECK ((trace_event_id IS NULL AND trace_event_sequence IS NULL)
        OR (trace_event_id IS NOT NULL AND trace_event_sequence IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX command_idempotency_expiry_idx ON command_idempotency (expires_at)
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE core_storage_identity (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    store_id VARCHAR(36) NOT NULL UNIQUE,
    history_id VARCHAR(36) NOT NULL UNIQUE,
    initialization_id VARCHAR(36) NOT NULL UNIQUE,
    bootstrap_digest VARCHAR(64) NOT NULL,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    FOREIGN KEY (store_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER core_identity_append_only_upd BEFORE UPDATE ON core_storage_identity FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20004,MESSAGE_TEXT='Core identity is immutable';
END
/
CREATE TRIGGER core_identity_append_only_del BEFORE DELETE ON core_storage_identity FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20004,MESSAGE_TEXT='Core identity is immutable';
END
/
CREATE TABLE core_storage_history_receipts (
    receipt_id VARCHAR(36) PRIMARY KEY,
    kind VARCHAR(7) NOT NULL CHECK (kind IN ('anchor', 'history')),
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    payload_digest VARCHAR(64) NOT NULL,
    FOREIGN KEY (receipt_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER core_history_append_only_upd BEFORE UPDATE ON core_storage_history_receipts FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20005,MESSAGE_TEXT='Core history receipts are immutable';
END
/
CREATE TRIGGER core_history_append_only_del BEFORE DELETE ON core_storage_history_receipts FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20005,MESSAGE_TEXT='Core history receipts are immutable';
END
/
CREATE TABLE core_history_deletion_exclusions (
    history_id VARCHAR(36) NOT NULL,
    conversation_id VARCHAR(36) NOT NULL,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    payload_digest VARCHAR(64) NOT NULL,
    PRIMARY KEY (history_id, conversation_id),
    FOREIGN KEY (history_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER core_exclusions_append_only_upd BEFORE UPDATE ON core_history_deletion_exclusions FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20006,MESSAGE_TEXT='Core deletion exclusions are immutable';
END
/
CREATE TRIGGER core_exclusions_append_only_del BEFORE DELETE ON core_history_deletion_exclusions FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20006,MESSAGE_TEXT='Core deletion exclusions are immutable';
END
/
CREATE TABLE local_identity_bindings (
    local_binding VARCHAR(19) PRIMARY KEY CHECK (local_binding='local.node.operator'),
    principal_id VARCHAR(36) NOT NULL UNIQUE,
    private_space_id VARCHAR(36) NOT NULL UNIQUE,
    ownership_relation_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    CHECK (principal_id <> private_space_id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE resource_ownerships (
    resource_id VARCHAR(36) PRIMARY KEY,
    principal_id VARCHAR(36) NOT NULL,
    private_space_id VARCHAR(36) NOT NULL,
    ownership_relation_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    CHECK (resource_id <> principal_id AND resource_id <> private_space_id),
    CHECK (principal_id <> private_space_id),
    FOREIGN KEY (resource_id) REFERENCES branes(id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX resource_ownerships_scope_idx
    ON resource_ownerships(principal_id, private_space_id, resource_id)
/
CREATE TABLE managed_memberships (
    context_id VARCHAR(255) NOT NULL,
    principal_id VARCHAR(36) NOT NULL,
    private_space_id VARCHAR(36) NOT NULL UNIQUE,
    ownership_relation_id VARCHAR(36) NOT NULL,
    binding_event_id VARCHAR(36) NOT NULL UNIQUE,
    state VARCHAR(7) NOT NULL CHECK (state IN ('active','revoked')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    source_event_id VARCHAR(36) NOT NULL,
    PRIMARY KEY (context_id, principal_id),
    CHECK (principal_id <> private_space_id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (binding_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE managed_identity_bindings (
    binding_key BINARY(32) PRIMARY KEY,
    context_id VARCHAR(255) NOT NULL,
    issuer LONGTEXT NOT NULL,
    subject VARCHAR(255) NOT NULL,
    principal_id VARCHAR(36) NOT NULL,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    FOREIGN KEY (context_id, principal_id) REFERENCES managed_memberships(context_id, principal_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE connections (
    connection_id VARCHAR(37) PRIMARY KEY,
    display_name LONGTEXT NOT NULL,
    connection_type_id LONGTEXT NOT NULL,
    declaring_plugin_id LONGTEXT NOT NULL,
    connection_type_digest VARCHAR(71) NOT NULL,
    settings_json LONGTEXT NOT NULL CHECK (JSON_VALID(settings_json)=1),
    secret_refs_json LONGTEXT NOT NULL CHECK (JSON_VALID(secret_refs_json)=1),
    status VARCHAR(8) NOT NULL CHECK (status IN ('active', 'disabled', 'deleted')),
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    updated_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    disabled_at VARCHAR(24),
    deleted_at VARCHAR(24),
    CHECK (
        (status='active' AND disabled_at IS NULL AND deleted_at IS NULL)
        OR (status='disabled' AND disabled_at IS NOT NULL AND deleted_at IS NULL)
        OR (status='deleted' AND deleted_at IS NOT NULL)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE connection_defaults (
    type_key BINARY(32) PRIMARY KEY,
    connection_type_id LONGTEXT NOT NULL,
    connection_id VARCHAR(37) NOT NULL,
    set_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    FOREIGN KEY (connection_id) REFERENCES connections(connection_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE permission_grants (
    coordinate_key BINARY(32) PRIMARY KEY,
    caller_key BINARY(32) NOT NULL,
    capability_key BINARY(32) NOT NULL,
    scope_key BINARY(32) NOT NULL,
    caller_plugin_id LONGTEXT NOT NULL,
    capability_name LONGTEXT NOT NULL,
    risk_class VARCHAR(32) NOT NULL CHECK (risk_class IN
        ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    granted_by LONGTEXT,
    granted_at VARCHAR(24) NOT NULL,
    status VARCHAR(7) NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_by LONGTEXT,
    revoked_at VARCHAR(24),
    CHECK ((status='active' AND revoked_by IS NULL AND revoked_at IS NULL)
        OR (status='revoked' AND revoked_at IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX permission_grants_caller_idx ON permission_grants (caller_key,
    status)
/
CREATE INDEX permission_grants_capability_idx ON permission_grants (capability_key,
    status)
/
CREATE INDEX permission_grants_scope_idx ON permission_grants (scope_key,
    status)
/
CREATE TABLE scoped_permission_grants (
    coordinate_key BINARY(32) PRIMARY KEY,
    caller_key BINARY(32) NOT NULL,
    capability_key BINARY(32) NOT NULL,
    scope_key BINARY(32) NOT NULL,
    caller_plugin_id LONGTEXT NOT NULL,
    capability_name LONGTEXT NOT NULL,
    risk_class VARCHAR(32) NOT NULL CHECK (risk_class IN
        ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    authority_scope_schema_id LONGTEXT NOT NULL,
    authority_scope_digest VARCHAR(71) NOT NULL,
    authority_scope_json LONGTEXT NOT NULL CHECK (JSON_VALID(authority_scope_json)=1),
    granted_by LONGTEXT,
    granted_at VARCHAR(24) NOT NULL,
    status VARCHAR(7) NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_by LONGTEXT,
    revoked_at VARCHAR(24),
    CHECK ((status='active' AND revoked_by IS NULL AND revoked_at IS NULL)
        OR (status='revoked' AND revoked_at IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX scoped_permission_grants_caller_idx ON scoped_permission_grants (caller_key,
    status)
/
CREATE INDEX scoped_permission_grants_capability_idx ON scoped_permission_grants (capability_key,
    status)
/
CREATE INDEX scoped_permission_grants_scope_idx ON scoped_permission_grants (scope_key,
    status)
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE jobs (
    id VARCHAR(36) PRIMARY KEY,
    job_type LONGTEXT NOT NULL,
    job_type_key BINARY(32) NOT NULL,
    state VARCHAR(9) NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    updated_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX jobs_created_idx ON jobs (created_at,
    id)
/
CREATE INDEX jobs_type_created_idx ON jobs (job_type_key,
    created_at,
    id)
/
CREATE TABLE runs (
    id VARCHAR(36) PRIMARY KEY,
    job_id VARCHAR(36) NOT NULL,
    state VARCHAR(9) NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    updated_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX runs_job_created_idx ON runs (job_id,
    created_at,
    id)
/
CREATE TABLE moves (
    id VARCHAR(36) PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL,
    sequence BIGINT NOT NULL CHECK (sequence BETWEEN 1 AND 9223372036854775807),
    move_type LONGTEXT NOT NULL,
    state VARCHAR(9) NOT NULL CHECK (state IN ('pending','running','completed','failed','skipped')),
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    updated_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    UNIQUE (run_id, sequence),
    FOREIGN KEY (run_id) REFERENCES runs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE plugin_lifecycle (
    plugin_key BINARY(32) PRIMARY KEY,
    plugin_id LONGTEXT NOT NULL,
    name LONGTEXT NOT NULL,
    version LONGTEXT NOT NULL,
    source_root LONGTEXT NOT NULL,
    manifest_path LONGTEXT NOT NULL,
    state VARCHAR(9) NOT NULL CHECK (state IN ('installed','enabled','disabled')),
    installed_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    updated_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE settings (
    coordinate_key BINARY(32) PRIMARY KEY,
    scope_key BINARY(32) NOT NULL,
    document_key BINARY(32) NOT NULL,
    scope_type LONGTEXT NOT NULL,
    scope_id LONGTEXT NOT NULL,
    setting_key LONGTEXT NOT NULL,
    value_json LONGTEXT NOT NULL CHECK (JSON_VALID(value_json)=1),
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    updated_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX settings_scope_idx ON settings (scope_key)
/
CREATE INDEX settings_document_idx ON settings (document_key)
/
