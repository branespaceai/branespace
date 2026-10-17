CREATE TABLE structured_content_objects (
    object_id VARCHAR(64) PRIMARY KEY CHECK (REGEXP_LIKE(object_id,'^[0-9a-f]{64}$','c')),
    size_bytes BIGINT NOT NULL CHECK (size_bytes>0),
    payload_text LONGTEXT NOT NULL,
    CHECK (
        JSON_VALID(payload_text) AND JSON_TYPE(CAST(payload_text AS JSON))='OBJECT'
        AND OCTET_LENGTH(payload_text)=size_bytes
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE structured_content_references (
    brane_id VARCHAR(512) NOT NULL,
    object_id VARCHAR(64) NOT NULL,
    schema_id VARCHAR(512) NOT NULL CHECK (CHAR_LENGTH(TRIM(schema_id))>0 AND schema_id=TRIM(schema_id)),
    PRIMARY KEY (brane_id,object_id),
    FOREIGN KEY (brane_id) REFERENCES branes(id),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX structured_content_ref_object ON structured_content_references(object_id)
/

-- A Core-local current version retains its exact database-owned document.
ALTER TABLE plugin_domain_record_current ADD CONSTRAINT domain_record_content_fk
    FOREIGN KEY (current_version_brane_id,content_object_id)
    REFERENCES structured_content_references(brane_id,object_id)
/
CREATE TRIGGER structured_content_no_update BEFORE UPDATE ON structured_content_objects FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Structured content is immutable';
END
/
CREATE TRIGGER structured_content_ref_no_upd BEFORE UPDATE ON structured_content_references FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Structured content reference is immutable';
END
/
CREATE TRIGGER structured_content_prune AFTER DELETE ON structured_content_references FOR EACH ROW
BEGIN
    DELETE FROM structured_content_objects WHERE object_id=OLD.object_id
        AND NOT EXISTS (SELECT 1 FROM structured_content_references WHERE object_id=OLD.object_id);
END
/

-- Installed after the fresh schema has created both parent tables.
ALTER TABLE scheduled_task_definitions ADD CONSTRAINT scheduled_definition_content_fk
    FOREIGN KEY(schedule_id, content_object_id)
    REFERENCES structured_content_references(brane_id, object_id)
/

-- Normalized managed command projections in the selected database.
CREATE TABLE captured_model_profile_revisions (
    revision VARCHAR(36) PRIMARY KEY NOT NULL CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    preset_id VARCHAR(39) NOT NULL,
    source_event_id VARCHAR(512) NOT NULL UNIQUE,
    display_name VARCHAR(128) NOT NULL CHECK (OCTET_LENGTH(display_name) BETWEEN 1 AND 128),
    agent_provider_id VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(agent_provider_id) BETWEEN 1 AND 255),
    agent_provider_plugin_id VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(agent_provider_plugin_id) BETWEEN 1 AND 255),
    model_provider_id VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(model_provider_id) BETWEEN 1 AND 255),
    model_provider_plugin_id VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(model_provider_plugin_id) BETWEEN 1 AND 255),
    model_id VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(model_id) BETWEEN 1 AND 255),
    FOREIGN KEY (preset_id) REFERENCES agent_run_model_only_composition_presets(preset_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE captured_file_objects (
    object_id VARCHAR(64) PRIMARY KEY NOT NULL CHECK (REGEXP_LIKE(object_id,'^[0-9a-f]{64}$','c')),
    size_bytes BIGINT NOT NULL CHECK (size_bytes BETWEEN 0 AND 16777216)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE captured_artifact_versions (
    artifact_version_id VARCHAR(512) PRIMARY KEY NOT NULL,
    artifact_id VARCHAR(512) NOT NULL,
    content_object_id VARCHAR(64) NOT NULL,
    FOREIGN KEY (artifact_version_id) REFERENCES branes(id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_id) REFERENCES branes(id),
    FOREIGN KEY (content_object_id) REFERENCES captured_file_objects(object_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE managed_input_commands (
    object_id VARCHAR(64) PRIMARY KEY NOT NULL,
    profile_revision VARCHAR(36) NOT NULL,
    recipient_digest VARCHAR(71),
    CHECK (recipient_digest IS NULL OR (REGEXP_LIKE(recipient_digest,'^sha256:[0-9a-f]{64}$','c'))),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_model_profile_revisions(revision)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE managed_input_text_blocks (
    object_id VARCHAR(64) NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 64),
    block_text TEXT NOT NULL,
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES managed_input_commands(object_id) ON DELETE CASCADE,
    CHECK (OCTET_LENGTH(block_text) BETWEEN 1 AND 16384)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE managed_input_attachments (
    object_id VARCHAR(64) NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 8),
    artifact_version_id VARCHAR(512) NOT NULL,
    display_name VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(display_name) BETWEEN 1 AND 255),
    media_type VARCHAR(127) NOT NULL CHECK (OCTET_LENGTH(media_type) BETWEEN 1 AND 127),
    PRIMARY KEY (object_id,position),
    UNIQUE (object_id,artifact_version_id),
    FOREIGN KEY (object_id) REFERENCES managed_input_commands(object_id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_version_id) REFERENCES captured_artifact_versions(artifact_version_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX captured_model_profile_revisions_preset_id_idx ON captured_model_profile_revisions(preset_id)
/
CREATE INDEX captured_artifact_versions_artifact_id_idx ON captured_artifact_versions(artifact_id)
/
CREATE INDEX captured_artifact_versions_content_object_id_idx ON captured_artifact_versions(content_object_id)
/
CREATE INDEX managed_input_commands_profile_revision_idx ON managed_input_commands(profile_revision)
/
CREATE INDEX managed_input_attachments_artifact_version_id_idx ON managed_input_attachments(artifact_version_id)
/

-- Fresh schema: a current input must retain content under its own identity.
ALTER TABLE conversation_pending_inputs ADD CONSTRAINT pending_input_content_fk
    FOREIGN KEY(input_id,command_object_id)
    REFERENCES structured_content_references(brane_id,object_id)
/

-- Steering is an exact relational command, not a JSON read model.
CREATE TABLE personal_steering_commands (
    object_id VARCHAR(64) PRIMARY KEY NOT NULL,
    command_text TEXT NOT NULL,
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    authority_scope VARCHAR(512) CHECK (OCTET_LENGTH(authority_scope) BETWEEN 1 AND 512),
    shell_origin VARCHAR(2048) CHECK (OCTET_LENGTH(shell_origin) BETWEEN 1 AND 2048),
    presenter_session_id VARCHAR(36) CHECK (OCTET_LENGTH(presenter_session_id)=36),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE,
    CHECK (
        (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL)
        OR (surface_present=1 AND authority_scope IS NOT NULL AND shell_origin IS NOT NULL
            AND presenter_session_id IS NOT NULL)
    ),
    CHECK (OCTET_LENGTH(command_text) BETWEEN 1 AND 16384)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE captured_sequential_profile_revisions (
    revision VARCHAR(36) PRIMARY KEY NOT NULL CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    preset_id VARCHAR(39) NOT NULL,
    source_event_id VARCHAR(512) NOT NULL UNIQUE,
    FOREIGN KEY (preset_id) REFERENCES agent_run_sequential_composition_presets(preset_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE routing_profile_candidates (
    profile_id varchar(39) COLLATE utf8mb4_0900_bin NOT NULL,
    position INT NOT NULL CHECK (position BETWEEN 1 AND 32),
    alias varchar(64) COLLATE utf8mb4_0900_bin NOT NULL CHECK (OCTET_LENGTH(alias) BETWEEN 1 AND 64),
    model_revision varchar(36) COLLATE utf8mb4_0900_bin,
    sequential_revision varchar(36) COLLATE utf8mb4_0900_bin,
    description varchar(4096) COLLATE utf8mb4_0900_bin NOT NULL CHECK (OCTET_LENGTH(description)<=4096),
    PRIMARY KEY (profile_id,position),
    UNIQUE (profile_id,alias),
    FOREIGN KEY (profile_id) REFERENCES routing_profiles(profile_id) ON DELETE CASCADE,
    FOREIGN KEY (model_revision) REFERENCES captured_model_profile_revisions(revision),
    FOREIGN KEY (sequential_revision) REFERENCES captured_sequential_profile_revisions(revision),
    CHECK ((model_revision IS NOT NULL AND sequential_revision IS NULL)
        OR (model_revision IS NULL AND sequential_revision IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE routing_profile_fallbacks (
    profile_id varchar(39) COLLATE utf8mb4_0900_bin PRIMARY KEY,
    alias varchar(64) COLLATE utf8mb4_0900_bin NOT NULL,
    FOREIGN KEY (profile_id,alias) REFERENCES routing_profile_candidates(profile_id,alias) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/


-- Personal execution-command kinds and normalized ordinary conversation intent.
CREATE TABLE personal_command_kinds (
    object_id VARCHAR(64) PRIMARY KEY NOT NULL,
    command_kind VARCHAR(16) NOT NULL CHECK (command_kind IN ('ordinary_text','ordinary','function_tools','routing')),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
-- Schedule-owned metadata is a relational projection of retained definitions.
CREATE TABLE scheduled_definition_metadata (
    object_id VARCHAR(64) PRIMARY KEY NOT NULL,
    title VARCHAR(160) NOT NULL CHECK (CHAR_LENGTH(title) BETWEEN 1 AND 160 AND CHAR_LENGTH(TRIM(title))>0),
    provider_id VARCHAR(255) NOT NULL CHECK (CHAR_LENGTH(provider_id) BETWEEN 1 AND 255 AND CHAR_LENGTH(TRIM(provider_id))>0),
    conversation_mode VARCHAR(5) NOT NULL CHECK (conversation_mode IN ('new','reuse')),
    frequency VARCHAR(7) NOT NULL CHECK (frequency IN ('once','hourly','daily','weekly','monthly')),
    timezone VARCHAR(100) NOT NULL CHECK (CHAR_LENGTH(timezone) BETWEEN 1 AND 100 AND CHAR_LENGTH(TRIM(timezone))>0),
    hour INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
    minute INTEGER NOT NULL CHECK (minute BETWEEN 0 AND 59),
    weekday INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
    monthday INTEGER NOT NULL CHECK (monthday BETWEEN 1 AND 31),
    once_at VARCHAR(20),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK ((frequency='once' AND once_at IS NOT NULL AND CHAR_LENGTH(once_at)=20 AND REGEXP_LIKE(once_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$','c'))
        OR (frequency<>'once' AND once_at IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
ALTER TABLE scheduled_task_definitions ADD CONSTRAINT scheduled_definition_metadata_fk
    FOREIGN KEY(content_object_id) REFERENCES scheduled_definition_metadata(object_id)
/

CREATE TABLE personal_ordinary_commands (
    object_id VARCHAR(64) PRIMARY KEY NOT NULL,
    profile_revision VARCHAR(36) NOT NULL,
    model_id VARCHAR(1020) CHECK (OCTET_LENGTH(model_id) BETWEEN 1 AND 1020 AND CHAR_LENGTH(model_id) BETWEEN 1 AND 255),
    model_id_present INTEGER NOT NULL CHECK (model_id_present IN (0,1)),
    attachments_present INTEGER NOT NULL CHECK (attachments_present IN (0,1)),
    attachment_egress_confirmed_present INTEGER NOT NULL CHECK (attachment_egress_confirmed_present IN (0,1)),
    sequential_preset_id_present INTEGER NOT NULL CHECK (sequential_preset_id_present IN (0,1)),
    sequential_preset_revision_present INTEGER NOT NULL CHECK (sequential_preset_revision_present IN (0,1)),
    run_defaults_present INTEGER NOT NULL CHECK (run_defaults_present IN (0,1)),
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    authority_scope VARCHAR(512) CHECK (OCTET_LENGTH(authority_scope) BETWEEN 1 AND 512),
    shell_origin VARCHAR(2048) CHECK (OCTET_LENGTH(shell_origin) BETWEEN 1 AND 2048),
    presenter_session_id VARCHAR(36) CHECK (OCTET_LENGTH(presenter_session_id)=36),
    sequential_revision VARCHAR(36),
    attachment_egress_confirmed INTEGER NOT NULL CHECK (attachment_egress_confirmed IN (0,1)),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_model_profile_revisions(revision),
    FOREIGN KEY (sequential_revision) REFERENCES captured_sequential_profile_revisions(revision),
    CHECK (sequential_revision IS NULL OR (sequential_preset_id_present=1 AND sequential_preset_revision_present=1)),
    CHECK (attachment_egress_confirmed=0 OR (attachments_present=1 AND attachment_egress_confirmed_present=1)),
    CHECK (model_id IS NULL OR model_id_present=1),
    CHECK (surface_present=1 OR (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE personal_command_text_blocks (
    object_id VARCHAR(64) NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    block_text TEXT NOT NULL,
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK (OCTET_LENGTH(block_text) BETWEEN 1 AND 16384)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX personal_ordinary_commands_profile_idx ON personal_ordinary_commands(profile_revision)
/

-- Typed Agent/contextual command controls and ordered child selections.
CREATE TABLE personal_command_run_defaults (
    object_id VARCHAR(64) PRIMARY KEY NOT NULL,
    computer_allowance BIGINT NOT NULL CHECK (computer_allowance BETWEEN 1 AND 9007199254740991),
    delegation_lifetime_seconds BIGINT NOT NULL CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991),
    response_operators_present INTEGER NOT NULL CHECK (response_operators_present IN (0,1)),
    FOREIGN KEY (object_id) REFERENCES personal_ordinary_commands(object_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE personal_command_response_operators (
    object_id VARCHAR(64) NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    provider_id VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(provider_id) BETWEEN 1 AND 255),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_command_run_defaults(object_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE personal_command_attachments (
    object_id VARCHAR(64) NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 8),
    artifact_version_id VARCHAR(512) NOT NULL,
    display_name VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(display_name) BETWEEN 1 AND 255),
    media_type VARCHAR(127) NOT NULL CHECK (OCTET_LENGTH(media_type) BETWEEN 1 AND 127),
    PRIMARY KEY (object_id,position),
    UNIQUE (object_id,artifact_version_id),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_version_id) REFERENCES captured_artifact_versions(artifact_version_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX captured_sequential_profile_preset_idx ON captured_sequential_profile_revisions(preset_id)
/
CREATE INDEX personal_command_sequential_idx ON personal_ordinary_commands(sequential_revision)
/
CREATE INDEX personal_command_artifact_idx ON personal_command_attachments(artifact_version_id)
/

-- Function-tool intent, exact binding witnesses and opaque plugin arguments.

CREATE TABLE captured_tool_binding_references (
    binding_digest VARCHAR(71) PRIMARY KEY NOT NULL CHECK (REGEXP_LIKE(binding_digest,'^sha256:[0-9a-f]{64}$','c')),
    binding_id VARCHAR(36) NOT NULL CHECK (REGEXP_LIKE(binding_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$','c')),
    source_event_id VARCHAR(512) NOT NULL,
    binding_position INTEGER NOT NULL CHECK (binding_position BETWEEN 1 AND 32),
    UNIQUE (source_event_id,binding_position),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE captured_routing_profile_revisions (
    revision VARCHAR(36) PRIMARY KEY NOT NULL CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    profile_id VARCHAR(39) NOT NULL,
    source_event_id VARCHAR(512) NOT NULL UNIQUE,
    FOREIGN KEY (profile_id) REFERENCES routing_profiles(profile_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE personal_execution_controls (
    object_id VARCHAR(64) NOT NULL,
    computer_allowance BIGINT NOT NULL CHECK (computer_allowance BETWEEN 1 AND 9007199254740991),
    delegation_lifetime_seconds BIGINT NOT NULL CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991),
    attachments_present INTEGER NOT NULL CHECK (attachments_present IN (0,1)),
    attachment_egress_confirmed_present INTEGER NOT NULL CHECK (attachment_egress_confirmed_present IN (0,1)),
    read_requests_present INTEGER NOT NULL CHECK (read_requests_present IN (0,1)),
    response_construction_present INTEGER NOT NULL CHECK (response_construction_present IN (0,1)),
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    attachment_egress_confirmed INTEGER NOT NULL CHECK (attachment_egress_confirmed IN (0,1)),
    response_selection_present INTEGER NOT NULL CHECK (response_selection_present IN (0,1)),
    authority_scope VARCHAR(512) CHECK (OCTET_LENGTH(authority_scope) BETWEEN 1 AND 512),
    shell_origin VARCHAR(2048) CHECK (OCTET_LENGTH(shell_origin) BETWEEN 1 AND 2048),
    presenter_session_id VARCHAR(36) CHECK (OCTET_LENGTH(presenter_session_id)=36),
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK (attachment_egress_confirmed=0 OR (attachments_present=1 AND attachment_egress_confirmed_present=1)),
    CHECK (response_selection_present=0 OR response_construction_present=1),
    CHECK (surface_present=1 OR (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE personal_tool_commands (
    object_id VARCHAR(64) NOT NULL,
    profile_revision VARCHAR(36) NOT NULL,
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_sequential_profile_revisions(revision)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE personal_router_commands (
    object_id VARCHAR(64) NOT NULL,
    profile_revision VARCHAR(36) NOT NULL,
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_routing_profile_revisions(revision)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE personal_execution_read_requests (
    object_id VARCHAR(64) NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    maximum_call_count INTEGER NOT NULL CHECK (maximum_call_count BETWEEN 1 AND 32),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE personal_execution_read_bindings (
    object_id VARCHAR(64) NOT NULL,
    request_position INTEGER NOT NULL CHECK (request_position BETWEEN 1 AND 32),
    binding_digest VARCHAR(71) NOT NULL,
    PRIMARY KEY (object_id,request_position,binding_digest),
    FOREIGN KEY (object_id,request_position) REFERENCES personal_execution_read_requests(object_id,position) ON DELETE CASCADE,
    FOREIGN KEY (binding_digest) REFERENCES captured_tool_binding_references(binding_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE personal_execution_read_arguments (
    object_id VARCHAR(64) NOT NULL,
    request_position INTEGER NOT NULL CHECK (request_position BETWEEN 1 AND 32),
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    arguments_json LONGTEXT NOT NULL CHECK (JSON_VALID(arguments_json) AND JSON_TYPE(CAST(arguments_json AS JSON))='OBJECT' AND OCTET_LENGTH(arguments_json) BETWEEN 2 AND 131072),
    PRIMARY KEY (object_id,request_position,position),
    FOREIGN KEY (object_id,request_position) REFERENCES personal_execution_read_requests(object_id,position) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TABLE personal_execution_response_operators (
    object_id VARCHAR(64) NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    provider_id VARCHAR(255) NOT NULL CHECK (OCTET_LENGTH(provider_id) BETWEEN 1 AND 255),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX personal_tool_profile_idx ON personal_tool_commands(profile_revision)
/
CREATE INDEX personal_tool_read_binding_idx ON personal_execution_read_bindings(binding_digest)
/
CREATE INDEX personal_router_profile_idx ON personal_router_commands(profile_revision)
/
CREATE INDEX captured_router_profile_idx ON captured_routing_profile_revisions(profile_id)
/
