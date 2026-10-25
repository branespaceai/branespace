CREATE TABLE structured_content_objects (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY CHECK (
        DATALENGTH(object_id)=128 AND object_id NOT LIKE N'%[^0-9a-f]%'
    ),
    size_bytes BIGINT NOT NULL CHECK (size_bytes>0),
    payload_text NVARCHAR(MAX) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK (
        ISJSON(payload_text,OBJECT)=1
        AND DATALENGTH(CONVERT(VARCHAR(MAX),payload_text COLLATE Latin1_General_100_BIN2_UTF8))=size_bytes
    )
)
/
CREATE TABLE structured_content_references (
    brane_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES branes(id),
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES structured_content_objects(object_id),
    schema_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        LEN(TRIM(schema_id))>0 AND DATALENGTH(schema_id)=DATALENGTH(TRIM(schema_id))
    ),
    PRIMARY KEY NONCLUSTERED (brane_id,object_id)
)
/
CREATE INDEX structured_content_ref_object ON structured_content_references(object_id)
/
-- A Core-local current version retains its exact database-owned document.
ALTER TABLE plugin_domain_record_current ADD CONSTRAINT domain_record_content_fk
    FOREIGN KEY (current_version_brane_id,content_object_id)
    REFERENCES structured_content_references(brane_id,object_id)
/
CREATE TRIGGER structured_content_no_update ON structured_content_objects INSTEAD OF UPDATE
AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Structured content is immutable',1; END
/
CREATE TRIGGER structured_content_ref_no_upd ON structured_content_references INSTEAD OF UPDATE
AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Structured content reference is immutable',1; END
/
CREATE TRIGGER structured_content_prune ON structured_content_references AFTER DELETE
AS BEGIN
    SET XACT_ABORT OFF; SET NOCOUNT ON;
    DELETE o FROM structured_content_objects o JOIN deleted d ON d.object_id=o.object_id
        WHERE NOT EXISTS (SELECT 1 FROM structured_content_references r WHERE r.object_id=o.object_id);
END
/
-- Installed after the fresh schema has created both parent tables.
ALTER TABLE scheduled_task_definitions ADD CONSTRAINT scheduled_definition_content_fk
    FOREIGN KEY(schedule_id, content_object_id)
    REFERENCES structured_content_references(brane_id, object_id)
/
-- Normalized managed command projections in the selected database.
CREATE TABLE captured_model_profile_revisions (
    revision NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    preset_id NVARCHAR(39) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT captured_model_profile_revisions_uq_1 UNIQUE,
    display_name NVARCHAR(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),display_name COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 128),
    agent_provider_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),agent_provider_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    agent_provider_plugin_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),agent_provider_plugin_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    model_provider_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),model_provider_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    model_provider_plugin_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),model_provider_plugin_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    model_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),model_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    FOREIGN KEY (preset_id) REFERENCES agent_run_model_only_composition_presets(preset_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE TABLE captured_file_objects (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL CHECK (REGEXP_LIKE(object_id,'^[0-9a-f]{64}$','c')),
    size_bytes BIGINT NOT NULL CHECK (size_bytes BETWEEN 0 AND 16777216)
)
/
CREATE TABLE captured_artifact_versions (
    artifact_version_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL,
    artifact_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    content_object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (artifact_version_id) REFERENCES branes(id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_id) REFERENCES branes(id),
    FOREIGN KEY (content_object_id) REFERENCES captured_file_objects(object_id)
)
/
CREATE TABLE managed_input_commands (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL,
    profile_revision NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    recipient_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8,
    CHECK (recipient_digest IS NULL OR (REGEXP_LIKE(recipient_digest,'^sha256:[0-9a-f]{64}$','c'))),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_model_profile_revisions(revision)
)
/
CREATE TABLE managed_input_text_blocks (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 64),
    block_text NVARCHAR(MAX) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED (object_id,position),
    FOREIGN KEY (object_id) REFERENCES managed_input_commands(object_id) ON DELETE CASCADE,
    CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),block_text COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 16384)
)
/
CREATE TABLE managed_input_attachments (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 8),
    artifact_version_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    display_name NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),display_name COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    media_type NVARCHAR(127) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),media_type COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 127),
    PRIMARY KEY NONCLUSTERED (object_id,position),
    CONSTRAINT managed_input_attachments_uq_1 UNIQUE (object_id,artifact_version_id),
    FOREIGN KEY (object_id) REFERENCES managed_input_commands(object_id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_version_id) REFERENCES captured_artifact_versions(artifact_version_id)
)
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
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NOT NULL,
    command_text NVARCHAR(MAX) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    authority_scope NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),authority_scope COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 512),
    shell_origin NVARCHAR(2048) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),shell_origin COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 2048),
    presenter_session_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),presenter_session_id COLLATE Latin1_General_100_BIN2_UTF8))=36),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE,
    CHECK (
        (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL)
        OR (surface_present=1 AND authority_scope IS NOT NULL AND shell_origin IS NOT NULL
            AND presenter_session_id IS NOT NULL)
    ),
    CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),command_text COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 16384)
)
/
CREATE TABLE captured_sequential_profile_revisions (
    revision NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    preset_id NVARCHAR(39) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT captured_sequential_profile_revisions_uq_1 UNIQUE,
    FOREIGN KEY (preset_id) REFERENCES agent_run_sequential_composition_presets(preset_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE TABLE routing_profile_candidates (
    profile_id nvarchar(39) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    position INT NOT NULL CHECK (position BETWEEN 1 AND 32),
    alias nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),alias COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 64),
    model_revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    sequential_revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    description nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),description COLLATE Latin1_General_100_BIN2_UTF8))<=4096),
    PRIMARY KEY (profile_id,position),
    CONSTRAINT routing_profile_candidates_uq_1 UNIQUE (profile_id,alias),
    FOREIGN KEY (profile_id) REFERENCES routing_profiles(profile_id) ON DELETE CASCADE,
    FOREIGN KEY (model_revision) REFERENCES captured_model_profile_revisions(revision),
    FOREIGN KEY (sequential_revision) REFERENCES captured_sequential_profile_revisions(revision),
    CHECK ((model_revision IS NOT NULL AND sequential_revision IS NULL)
        OR (model_revision IS NULL AND sequential_revision IS NOT NULL))
)
/
CREATE TABLE routing_profile_fallbacks (
    profile_id nvarchar(39) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY,
    alias nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (profile_id,alias) REFERENCES routing_profile_candidates(profile_id,alias) ON DELETE CASCADE
)
/
-- Personal execution-command kinds and normalized ordinary conversation intent.
CREATE TABLE personal_command_kinds (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NOT NULL,
    command_kind NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (command_kind IN ('ordinary_text','ordinary','function_tools','routing')),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE
)
/
-- Schedule-owned metadata is a relational projection of retained definitions.
CREATE TABLE scheduled_definition_metadata (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NOT NULL,
    title NVARCHAR(320) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((title+N'#') COLLATE Latin1_General_100_CI_AS_SC)-1) BETWEEN 1 AND 160 AND (LEN((TRIM(title)+N'#') COLLATE Latin1_General_100_CI_AS_SC)-1)>0),
    provider_id NVARCHAR(510) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((provider_id+N'#') COLLATE Latin1_General_100_CI_AS_SC)-1) BETWEEN 1 AND 255 AND (LEN((TRIM(provider_id)+N'#') COLLATE Latin1_General_100_CI_AS_SC)-1)>0),
    conversation_mode NVARCHAR(5) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (conversation_mode IN ('new','reuse')),
    frequency NVARCHAR(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (frequency IN ('once','hourly','daily','weekly','monthly')),
    timezone NVARCHAR(200) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((timezone+N'#') COLLATE Latin1_General_100_CI_AS_SC)-1) BETWEEN 1 AND 100 AND (LEN((TRIM(timezone)+N'#') COLLATE Latin1_General_100_CI_AS_SC)-1)>0),
    hour INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
    minute INTEGER NOT NULL CHECK (minute BETWEEN 0 AND 59),
    weekday INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
    monthday INTEGER NOT NULL CHECK (monthday BETWEEN 1 AND 31),
    once_at NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8,
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK ((frequency='once' AND once_at IS NOT NULL AND DATALENGTH(once_at)=40 AND REGEXP_LIKE(once_at,N'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$','c'))
        OR (frequency<>'once' AND once_at IS NULL))
)
/
ALTER TABLE scheduled_task_definitions ADD CONSTRAINT scheduled_definition_metadata_fk
    FOREIGN KEY(content_object_id) REFERENCES scheduled_definition_metadata(object_id)
/
CREATE TABLE personal_ordinary_commands (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NOT NULL,
    profile_revision NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    model_id NVARCHAR(1020) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),model_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 1020 AND (LEN((model_id+N'#') COLLATE Latin1_General_100_CI_AS_SC)-1) BETWEEN 1 AND 255),
    model_id_present INTEGER NOT NULL CHECK (model_id_present IN (0,1)),
    attachments_present INTEGER NOT NULL CHECK (attachments_present IN (0,1)),
    attachment_egress_confirmed_present INTEGER NOT NULL CHECK (attachment_egress_confirmed_present IN (0,1)),
    sequential_preset_id_present INTEGER NOT NULL CHECK (sequential_preset_id_present IN (0,1)),
    sequential_preset_revision_present INTEGER NOT NULL CHECK (sequential_preset_revision_present IN (0,1)),
    run_defaults_present INTEGER NOT NULL CHECK (run_defaults_present IN (0,1)),
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    authority_scope NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),authority_scope COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 512),
    shell_origin NVARCHAR(2048) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),shell_origin COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 2048),
    presenter_session_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),presenter_session_id COLLATE Latin1_General_100_BIN2_UTF8))=36),
    sequential_revision NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8,
    attachment_egress_confirmed INTEGER NOT NULL CHECK (attachment_egress_confirmed IN (0,1)),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_model_profile_revisions(revision),
    FOREIGN KEY (sequential_revision) REFERENCES captured_sequential_profile_revisions(revision),
    CHECK (sequential_revision IS NULL OR (sequential_preset_id_present=1 AND sequential_preset_revision_present=1)),
    CHECK (attachment_egress_confirmed=0 OR (attachments_present=1 AND attachment_egress_confirmed_present=1)),
    CHECK (model_id IS NULL OR model_id_present=1),
    CHECK (surface_present=1 OR (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL))
)
/
CREATE TABLE personal_command_text_blocks (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    block_text NVARCHAR(MAX) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),block_text COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 16384)
)
/
CREATE INDEX personal_ordinary_commands_profile_idx ON personal_ordinary_commands(profile_revision)
/
-- Typed Agent/contextual command controls and ordered child selections.
CREATE TABLE personal_command_run_defaults (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NOT NULL,
    computer_allowance BIGINT NOT NULL CHECK (computer_allowance BETWEEN 1 AND 9007199254740991),
    delegation_lifetime_seconds BIGINT NOT NULL CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991),
    response_operators_present INTEGER NOT NULL CHECK (response_operators_present IN (0,1)),
    FOREIGN KEY (object_id) REFERENCES personal_ordinary_commands(object_id) ON DELETE CASCADE
)
/
CREATE TABLE personal_command_response_operators (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    provider_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),provider_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_command_run_defaults(object_id) ON DELETE CASCADE
)
/
CREATE TABLE personal_command_attachments (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 8),
    artifact_version_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    display_name NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),display_name COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    media_type NVARCHAR(127) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),media_type COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 127),
    PRIMARY KEY NONCLUSTERED (object_id,position),
    CONSTRAINT personal_command_attachments_uq_1 UNIQUE (object_id,artifact_version_id),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_version_id) REFERENCES captured_artifact_versions(artifact_version_id)
)
/
CREATE INDEX captured_sequential_profile_preset_idx ON captured_sequential_profile_revisions(preset_id)
/
CREATE INDEX personal_command_sequential_idx ON personal_ordinary_commands(sequential_revision)
/
CREATE INDEX personal_command_artifact_idx ON personal_command_attachments(artifact_version_id)
/
-- Function-tool intent, exact binding witnesses and opaque plugin arguments.

CREATE TABLE captured_tool_binding_references (
    binding_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NOT NULL CHECK (REGEXP_LIKE(binding_digest,'^sha256:[0-9a-f]{64}$','c')),
    binding_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(binding_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$','c')),
    source_event_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    binding_position INTEGER NOT NULL CHECK (binding_position BETWEEN 1 AND 32),
    CONSTRAINT captured_tool_binding_references_uq_1 UNIQUE NONCLUSTERED (source_event_id,binding_position),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE TABLE captured_routing_profile_revisions (
    revision NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    profile_id NVARCHAR(39) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT captured_routing_profile_revisions_uq_1 UNIQUE,
    FOREIGN KEY (profile_id) REFERENCES routing_profiles(profile_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE TABLE personal_execution_controls (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    computer_allowance BIGINT NOT NULL CHECK (computer_allowance BETWEEN 1 AND 9007199254740991),
    delegation_lifetime_seconds BIGINT NOT NULL CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991),
    attachments_present INTEGER NOT NULL CHECK (attachments_present IN (0,1)),
    attachment_egress_confirmed_present INTEGER NOT NULL CHECK (attachment_egress_confirmed_present IN (0,1)),
    read_requests_present INTEGER NOT NULL CHECK (read_requests_present IN (0,1)),
    response_construction_present INTEGER NOT NULL CHECK (response_construction_present IN (0,1)),
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    attachment_egress_confirmed INTEGER NOT NULL CHECK (attachment_egress_confirmed IN (0,1)),
    response_selection_present INTEGER NOT NULL CHECK (response_selection_present IN (0,1)),
    authority_scope NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),authority_scope COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 512),
    shell_origin NVARCHAR(2048) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),shell_origin COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 2048),
    presenter_session_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),presenter_session_id COLLATE Latin1_General_100_BIN2_UTF8))=36),
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK (attachment_egress_confirmed=0 OR (attachments_present=1 AND attachment_egress_confirmed_present=1)),
    CHECK (response_selection_present=0 OR response_construction_present=1),
    CHECK (surface_present=1 OR (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL))
)
/
CREATE TABLE personal_tool_commands (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    profile_revision NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_sequential_profile_revisions(revision)
)
/
CREATE TABLE personal_router_commands (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    profile_revision NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_routing_profile_revisions(revision)
)
/
CREATE TABLE personal_execution_read_requests (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    maximum_call_count INTEGER NOT NULL CHECK (maximum_call_count BETWEEN 1 AND 32),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE
)
/
CREATE TABLE personal_execution_read_bindings (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    request_position INTEGER NOT NULL CHECK (request_position BETWEEN 1 AND 32),
    binding_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY (object_id,request_position,binding_digest),
    FOREIGN KEY (object_id,request_position) REFERENCES personal_execution_read_requests(object_id,position) ON DELETE CASCADE,
    FOREIGN KEY (binding_digest) REFERENCES captured_tool_binding_references(binding_digest)
)
/
CREATE TABLE personal_execution_read_arguments (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    request_position INTEGER NOT NULL CHECK (request_position BETWEEN 1 AND 32),
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    arguments_json NVARCHAR(MAX) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(arguments_json,OBJECT)=1 AND DATALENGTH(CONVERT(VARCHAR(MAX),arguments_json COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 2 AND 131072),
    PRIMARY KEY (object_id,request_position,position),
    FOREIGN KEY (object_id,request_position) REFERENCES personal_execution_read_requests(object_id,position) ON DELETE CASCADE
)
/
CREATE TABLE personal_execution_response_operators (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    provider_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(VARCHAR(MAX),provider_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE
)
/
CREATE INDEX personal_tool_profile_idx ON personal_tool_commands(profile_revision)
/
CREATE INDEX personal_tool_read_binding_idx ON personal_execution_read_bindings(binding_digest)
/
CREATE INDEX personal_router_profile_idx ON personal_router_commands(profile_revision)
/
CREATE INDEX captured_router_profile_idx ON captured_routing_profile_revisions(profile_id)
/
