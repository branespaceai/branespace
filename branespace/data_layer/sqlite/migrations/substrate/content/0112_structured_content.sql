-- Exact structured bodies remain database data; physical artifacts stay files.
CREATE TABLE structured_content_objects (
    object_id TEXT PRIMARY KEY NOT NULL CHECK (
        length(object_id)=64 AND object_id NOT GLOB '*[^0-9a-f]*'
    ),
    size_bytes INTEGER NOT NULL CHECK (size_bytes>0),
    payload_text TEXT NOT NULL CHECK (
        typeof(payload_text)='text' AND json_valid(payload_text)
        AND json_type(payload_text)='object'
        AND length(CAST(payload_text AS BLOB))=size_bytes
    )
);

CREATE TABLE structured_content_references (
    brane_id TEXT NOT NULL REFERENCES branes(id),
    object_id TEXT NOT NULL REFERENCES structured_content_objects(object_id),
    schema_id TEXT NOT NULL CHECK (length(trim(schema_id))>0 AND schema_id=trim(schema_id)),
    PRIMARY KEY (brane_id,object_id)
);

CREATE INDEX structured_content_reference_object ON structured_content_references(object_id);

CREATE TRIGGER structured_content_object_no_update BEFORE UPDATE ON structured_content_objects
BEGIN
    SELECT RAISE(ABORT, 'Structured content is immutable');
END;

CREATE TRIGGER structured_content_reference_no_update BEFORE UPDATE ON structured_content_references
BEGIN
    SELECT RAISE(ABORT, 'Structured content reference is immutable');
END;

-- Removing the last brane reference removes its body in the same DB transaction.
CREATE TRIGGER structured_content_reference_prune AFTER DELETE ON structured_content_references
BEGIN
    DELETE FROM structured_content_objects WHERE object_id=OLD.object_id
        AND NOT EXISTS (
            SELECT 1 FROM structured_content_references WHERE object_id=OLD.object_id
        );
END;

-- Normalized managed command projections in the selected database.
CREATE TABLE captured_model_profile_revisions (
    revision TEXT PRIMARY KEY NOT NULL CHECK (length(revision)=36 AND substr(revision,1,4)='rev_' AND substr(revision,5) NOT GLOB '*[^0-9a-f]*'),
    preset_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL CHECK (length(CAST(display_name AS BLOB)) BETWEEN 1 AND 128),
    agent_provider_id TEXT NOT NULL CHECK (length(CAST(agent_provider_id AS BLOB)) BETWEEN 1 AND 255),
    agent_provider_plugin_id TEXT NOT NULL CHECK (length(CAST(agent_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255),
    model_provider_id TEXT NOT NULL CHECK (length(CAST(model_provider_id AS BLOB)) BETWEEN 1 AND 255),
    model_provider_plugin_id TEXT NOT NULL CHECK (length(CAST(model_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255),
    model_id TEXT NOT NULL CHECK (length(CAST(model_id AS BLOB)) BETWEEN 1 AND 255),
    FOREIGN KEY (preset_id) REFERENCES agent_run_model_only_composition_presets(preset_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE TABLE captured_file_objects (
    object_id TEXT PRIMARY KEY NOT NULL CHECK (length(object_id)=64 AND object_id NOT GLOB '*[^0-9a-f]*'),
    size_bytes BIGINT NOT NULL CHECK (size_bytes BETWEEN 0 AND 16777216)
);

CREATE TABLE captured_artifact_versions (
    artifact_version_id TEXT PRIMARY KEY NOT NULL,
    artifact_id TEXT NOT NULL,
    content_object_id TEXT NOT NULL,
    FOREIGN KEY (artifact_version_id) REFERENCES branes(id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_id) REFERENCES branes(id),
    FOREIGN KEY (content_object_id) REFERENCES captured_file_objects(object_id)
);

CREATE TABLE managed_input_commands (
    object_id TEXT PRIMARY KEY NOT NULL,
    profile_revision TEXT NOT NULL,
    recipient_digest TEXT,
    CHECK (recipient_digest IS NULL OR (length(recipient_digest)=71 AND substr(recipient_digest,1,7)='sha256:' AND substr(recipient_digest,8) NOT GLOB '*[^0-9a-f]*')),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_model_profile_revisions(revision)
);

CREATE TABLE managed_input_text_blocks (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 64),
    block_text TEXT NOT NULL,
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES managed_input_commands(object_id) ON DELETE CASCADE,
    CHECK (length(CAST(block_text AS BLOB)) BETWEEN 1 AND 16384)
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

CREATE INDEX captured_model_profile_revisions_preset_id_idx ON captured_model_profile_revisions(preset_id);

CREATE INDEX captured_artifact_versions_artifact_id_idx ON captured_artifact_versions(artifact_id);

CREATE INDEX captured_artifact_versions_content_object_id_idx ON captured_artifact_versions(content_object_id);

CREATE INDEX managed_input_commands_profile_revision_idx ON managed_input_commands(profile_revision);

CREATE INDEX managed_input_attachments_artifact_version_id_idx ON managed_input_attachments(artifact_version_id);

-- Steering is an exact relational command, not a JSON read model.
CREATE TABLE personal_steering_commands (
    object_id TEXT PRIMARY KEY NOT NULL,
    command_text TEXT NOT NULL,
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    authority_scope TEXT CHECK (length(CAST(authority_scope AS BLOB)) BETWEEN 1 AND 512),
    shell_origin TEXT CHECK (length(CAST(shell_origin AS BLOB)) BETWEEN 1 AND 2048),
    presenter_session_id TEXT CHECK (length(CAST(presenter_session_id AS BLOB))=36),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE,
    CHECK (
        (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL)
        OR (surface_present=1 AND authority_scope IS NOT NULL AND shell_origin IS NOT NULL
            AND presenter_session_id IS NOT NULL)
    ),
    CHECK (length(CAST(command_text AS BLOB)) BETWEEN 1 AND 16384)
);

CREATE TABLE captured_sequential_profile_revisions (
    revision TEXT PRIMARY KEY NOT NULL CHECK (length(revision)=36 AND substr(revision,1,4)='rev_' AND substr(revision,5) NOT GLOB '*[^0-9a-f]*'),
    preset_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE,
    FOREIGN KEY (preset_id) REFERENCES agent_run_sequential_composition_presets(preset_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE TABLE routing_profile_candidates (
    profile_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    alias TEXT NOT NULL CHECK (length(CAST(alias AS BLOB)) BETWEEN 1 AND 64),
    model_revision TEXT,
    sequential_revision TEXT,
    description TEXT NOT NULL CHECK (length(CAST(description AS BLOB))<=4096),
    PRIMARY KEY (profile_id,position),
    UNIQUE (profile_id,alias),
    FOREIGN KEY (profile_id) REFERENCES routing_profiles(profile_id) ON DELETE CASCADE,
    FOREIGN KEY (model_revision) REFERENCES captured_model_profile_revisions(revision),
    FOREIGN KEY (sequential_revision) REFERENCES captured_sequential_profile_revisions(revision),
    CHECK ((model_revision IS NOT NULL AND sequential_revision IS NULL)
        OR (model_revision IS NULL AND sequential_revision IS NOT NULL))
);

CREATE TABLE routing_profile_fallbacks (
    profile_id TEXT PRIMARY KEY NOT NULL,
    alias TEXT NOT NULL,
    FOREIGN KEY (profile_id,alias) REFERENCES routing_profile_candidates(profile_id,alias) ON DELETE CASCADE
);


-- Personal execution-command kinds and normalized ordinary conversation intent.
CREATE TABLE personal_command_kinds (
    object_id TEXT PRIMARY KEY NOT NULL,
    command_kind TEXT NOT NULL CHECK (command_kind IN ('ordinary_text','ordinary','function_tools','routing')),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE
);
-- Schedule-owned metadata is a relational projection of retained definitions.
CREATE TABLE scheduled_definition_metadata (
    object_id TEXT PRIMARY KEY NOT NULL,
    title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 160 AND length(trim(title))>0),
    provider_id TEXT NOT NULL CHECK (length(provider_id) BETWEEN 1 AND 255 AND length(trim(provider_id))>0),
    conversation_mode TEXT NOT NULL CHECK (conversation_mode IN ('new','reuse')),
    frequency TEXT NOT NULL CHECK (frequency IN ('once','hourly','daily','weekly','monthly')),
    timezone TEXT NOT NULL CHECK (length(timezone) BETWEEN 1 AND 100 AND length(trim(timezone))>0),
    hour INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23 AND typeof(hour)='integer'),
    minute INTEGER NOT NULL CHECK (minute BETWEEN 0 AND 59 AND typeof(minute)='integer'),
    weekday INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6 AND typeof(weekday)='integer'),
    monthday INTEGER NOT NULL CHECK (monthday BETWEEN 1 AND 31 AND typeof(monthday)='integer'),
    once_at TEXT,
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK ((frequency='once' AND once_at IS NOT NULL AND length(once_at)=20 AND once_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')
        OR (frequency<>'once' AND once_at IS NULL))
);

CREATE TABLE personal_ordinary_commands (
    object_id TEXT PRIMARY KEY NOT NULL,
    profile_revision TEXT NOT NULL,
    model_id TEXT CHECK (length(CAST(model_id AS BLOB)) BETWEEN 1 AND 1020 AND length(model_id) BETWEEN 1 AND 255),
    model_id_present INTEGER NOT NULL CHECK (model_id_present IN (0,1)),
    attachments_present INTEGER NOT NULL CHECK (attachments_present IN (0,1)),
    attachment_egress_confirmed_present INTEGER NOT NULL CHECK (attachment_egress_confirmed_present IN (0,1)),
    sequential_preset_id_present INTEGER NOT NULL CHECK (sequential_preset_id_present IN (0,1)),
    sequential_preset_revision_present INTEGER NOT NULL CHECK (sequential_preset_revision_present IN (0,1)),
    run_defaults_present INTEGER NOT NULL CHECK (run_defaults_present IN (0,1)),
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    authority_scope TEXT CHECK (length(CAST(authority_scope AS BLOB)) BETWEEN 1 AND 512),
    shell_origin TEXT CHECK (length(CAST(shell_origin AS BLOB)) BETWEEN 1 AND 2048),
    presenter_session_id TEXT CHECK (length(CAST(presenter_session_id AS BLOB))=36),
    sequential_revision TEXT,
    attachment_egress_confirmed INTEGER NOT NULL CHECK (attachment_egress_confirmed IN (0,1)),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_model_profile_revisions(revision),
    FOREIGN KEY (sequential_revision) REFERENCES captured_sequential_profile_revisions(revision),
    CHECK (sequential_revision IS NULL OR (sequential_preset_id_present=1 AND sequential_preset_revision_present=1)),
    CHECK (attachment_egress_confirmed=0 OR (attachments_present=1 AND attachment_egress_confirmed_present=1)),
    CHECK (model_id IS NULL OR model_id_present=1),
    CHECK (surface_present=1 OR (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL))
);
CREATE TABLE personal_command_text_blocks (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    block_text TEXT NOT NULL,
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK (length(CAST(block_text AS BLOB)) BETWEEN 1 AND 16384)
);
CREATE INDEX personal_ordinary_commands_profile_idx ON personal_ordinary_commands(profile_revision);

-- Typed Agent/contextual command controls and ordered child selections.
CREATE TABLE personal_command_run_defaults (
    object_id TEXT PRIMARY KEY NOT NULL,
    computer_allowance BIGINT NOT NULL CHECK (computer_allowance BETWEEN 1 AND 9007199254740991 AND typeof(computer_allowance)='integer'),
    delegation_lifetime_seconds BIGINT NOT NULL CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991 AND typeof(delegation_lifetime_seconds)='integer'),
    response_operators_present INTEGER NOT NULL CHECK (response_operators_present IN (0,1)),
    FOREIGN KEY (object_id) REFERENCES personal_ordinary_commands(object_id) ON DELETE CASCADE
);

CREATE TABLE personal_command_response_operators (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    provider_id TEXT NOT NULL CHECK (length(CAST(provider_id AS BLOB)) BETWEEN 1 AND 255),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_command_run_defaults(object_id) ON DELETE CASCADE
);

CREATE TABLE personal_command_attachments (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 8),
    artifact_version_id TEXT NOT NULL,
    display_name TEXT NOT NULL CHECK (length(CAST(display_name AS BLOB)) BETWEEN 1 AND 255),
    media_type TEXT NOT NULL CHECK (length(CAST(media_type AS BLOB)) BETWEEN 1 AND 127),
    PRIMARY KEY (object_id,position),
    UNIQUE (object_id,artifact_version_id),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_version_id) REFERENCES captured_artifact_versions(artifact_version_id)
);
CREATE INDEX captured_sequential_profile_preset_idx ON captured_sequential_profile_revisions(preset_id);
CREATE INDEX personal_command_sequential_idx ON personal_ordinary_commands(sequential_revision);
CREATE INDEX personal_command_artifact_idx ON personal_command_attachments(artifact_version_id);

-- Function-tool intent, exact binding witnesses and opaque plugin arguments.

CREATE TABLE captured_tool_binding_references (
    binding_digest TEXT PRIMARY KEY NOT NULL CHECK (length(binding_digest)=71 AND substr(binding_digest,1,7)='sha256:' AND substr(binding_digest,8) NOT GLOB '*[^0-9a-f]*'),
    binding_id TEXT NOT NULL CHECK (length(binding_id)=36),
    source_event_id TEXT NOT NULL,
    binding_position INTEGER NOT NULL CHECK (binding_position BETWEEN 1 AND 32),
    UNIQUE (source_event_id,binding_position),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE TABLE captured_routing_profile_revisions (
    revision TEXT PRIMARY KEY NOT NULL CHECK (length(revision)=36 AND substr(revision,1,4)='rev_' AND substr(revision,5) NOT GLOB '*[^0-9a-f]*'),
    profile_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE,
    FOREIGN KEY (profile_id) REFERENCES routing_profiles(profile_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE TABLE personal_execution_controls (
    object_id TEXT NOT NULL,
    computer_allowance BIGINT NOT NULL CHECK (computer_allowance BETWEEN 1 AND 9007199254740991 AND typeof(computer_allowance)='integer'),
    delegation_lifetime_seconds BIGINT NOT NULL CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991 AND typeof(delegation_lifetime_seconds)='integer'),
    attachments_present INTEGER NOT NULL CHECK (attachments_present IN (0,1)),
    attachment_egress_confirmed_present INTEGER NOT NULL CHECK (attachment_egress_confirmed_present IN (0,1)),
    read_requests_present INTEGER NOT NULL CHECK (read_requests_present IN (0,1)),
    response_construction_present INTEGER NOT NULL CHECK (response_construction_present IN (0,1)),
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    attachment_egress_confirmed INTEGER NOT NULL CHECK (attachment_egress_confirmed IN (0,1)),
    response_selection_present INTEGER NOT NULL CHECK (response_selection_present IN (0,1)),
    authority_scope TEXT CHECK (length(CAST(authority_scope AS BLOB)) BETWEEN 1 AND 512),
    shell_origin TEXT CHECK (length(CAST(shell_origin AS BLOB)) BETWEEN 1 AND 2048),
    presenter_session_id TEXT CHECK (length(CAST(presenter_session_id AS BLOB))=36),
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK (attachment_egress_confirmed=0 OR (attachments_present=1 AND attachment_egress_confirmed_present=1)),
    CHECK (response_selection_present=0 OR response_construction_present=1),
    CHECK (surface_present=1 OR (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL))
);

CREATE TABLE personal_tool_commands (
    object_id TEXT NOT NULL,
    profile_revision TEXT NOT NULL,
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_sequential_profile_revisions(revision)
);

CREATE TABLE personal_router_commands (
    object_id TEXT NOT NULL,
    profile_revision TEXT NOT NULL,
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_routing_profile_revisions(revision)
);

CREATE TABLE personal_execution_read_requests (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    maximum_call_count INTEGER NOT NULL CHECK (maximum_call_count BETWEEN 1 AND 32),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE
);

CREATE TABLE personal_execution_read_bindings (
    object_id TEXT NOT NULL,
    request_position INTEGER NOT NULL CHECK (request_position BETWEEN 1 AND 32),
    binding_digest TEXT NOT NULL,
    PRIMARY KEY (object_id,request_position,binding_digest),
    FOREIGN KEY (object_id,request_position) REFERENCES personal_execution_read_requests(object_id,position) ON DELETE CASCADE,
    FOREIGN KEY (binding_digest) REFERENCES captured_tool_binding_references(binding_digest)
);

CREATE TABLE personal_execution_read_arguments (
    object_id TEXT NOT NULL,
    request_position INTEGER NOT NULL CHECK (request_position BETWEEN 1 AND 32),
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    arguments_json TEXT NOT NULL CHECK (json_valid(arguments_json) AND json_type(arguments_json)='object' AND length(CAST(arguments_json AS BLOB)) BETWEEN 2 AND 131072),
    PRIMARY KEY (object_id,request_position,position),
    FOREIGN KEY (object_id,request_position) REFERENCES personal_execution_read_requests(object_id,position) ON DELETE CASCADE
);

CREATE TABLE personal_execution_response_operators (
    object_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    provider_id TEXT NOT NULL CHECK (length(CAST(provider_id AS BLOB)) BETWEEN 1 AND 255),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE
);
CREATE INDEX personal_tool_profile_idx ON personal_tool_commands(profile_revision);
CREATE INDEX personal_tool_read_binding_idx ON personal_execution_read_bindings(binding_digest);
CREATE INDEX personal_router_profile_idx ON personal_router_commands(profile_revision);
CREATE INDEX captured_router_profile_idx ON captured_routing_profile_revisions(profile_id);
