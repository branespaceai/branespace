CREATE TABLE structured_content_objects (
    object_id TEXT COLLATE "C" PRIMARY KEY CHECK (object_id ~ '^[0-9a-f]{64}$'),
    size_bytes BIGINT NOT NULL CHECK (size_bytes>0),
    payload_text TEXT NOT NULL CHECK (
        json_typeof(payload_text::json)='object' AND octet_length(payload_text)=size_bytes
    )
);

CREATE TABLE structured_content_references (
    brane_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    object_id TEXT COLLATE "C" NOT NULL REFERENCES structured_content_objects(object_id),
    schema_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(schema_id))>0 AND schema_id=btrim(schema_id)),
    PRIMARY KEY (brane_id,object_id)
);

CREATE INDEX structured_content_reference_object ON structured_content_references(object_id);

ALTER TABLE plugin_domain_record_current ADD CONSTRAINT domain_record_content_fk
    FOREIGN KEY (current_version_brane_id,content_object_id)
    REFERENCES structured_content_references(brane_id,object_id);

CREATE FUNCTION structured_content_no_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Structured content and its references are immutable';
END;
$$;

CREATE TRIGGER structured_content_object_no_update BEFORE UPDATE ON structured_content_objects
    FOR EACH ROW EXECUTE FUNCTION structured_content_no_update();

CREATE TRIGGER structured_content_reference_no_update BEFORE UPDATE ON structured_content_references
    FOR EACH ROW EXECUTE FUNCTION structured_content_no_update();

CREATE FUNCTION structured_content_prune() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM structured_content_objects WHERE object_id=OLD.object_id
        AND NOT EXISTS (SELECT 1 FROM structured_content_references WHERE object_id=OLD.object_id);
    RETURN OLD;
END;
$$;

CREATE TRIGGER structured_content_reference_prune AFTER DELETE ON structured_content_references
    FOR EACH ROW EXECUTE FUNCTION structured_content_prune();

ALTER TABLE scheduled_task_definitions ADD CONSTRAINT scheduled_definition_content_fk
    FOREIGN KEY(schedule_id, content_object_id)
    REFERENCES structured_content_references(brane_id, object_id);

CREATE TABLE captured_model_profile_revisions (
    revision TEXT COLLATE "C" PRIMARY KEY NOT NULL CHECK (revision ~ '^rev_[0-9a-f]{32}$'),
    preset_id TEXT COLLATE "C" NOT NULL,
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE,
    display_name TEXT COLLATE "C" NOT NULL CHECK (octet_length(display_name) BETWEEN 1 AND 128),
    agent_provider_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(agent_provider_id) BETWEEN 1 AND 255),
    agent_provider_plugin_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(agent_provider_plugin_id) BETWEEN 1 AND 255),
    model_provider_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(model_provider_id) BETWEEN 1 AND 255),
    model_provider_plugin_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(model_provider_plugin_id) BETWEEN 1 AND 255),
    model_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(model_id) BETWEEN 1 AND 255),
    FOREIGN KEY (preset_id) REFERENCES agent_run_model_only_composition_presets(preset_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE TABLE captured_file_objects (
    object_id TEXT COLLATE "C" PRIMARY KEY NOT NULL CHECK (object_id ~ '^[0-9a-f]{64}$'),
    size_bytes BIGINT NOT NULL CHECK (size_bytes BETWEEN 0 AND 16777216)
);

CREATE TABLE captured_artifact_versions (
    artifact_version_id TEXT COLLATE "C" PRIMARY KEY NOT NULL,
    artifact_id TEXT COLLATE "C" NOT NULL,
    content_object_id TEXT COLLATE "C" NOT NULL,
    FOREIGN KEY (artifact_version_id) REFERENCES branes(id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_id) REFERENCES branes(id),
    FOREIGN KEY (content_object_id) REFERENCES captured_file_objects(object_id)
);

CREATE TABLE managed_input_commands (
    object_id TEXT COLLATE "C" PRIMARY KEY NOT NULL,
    profile_revision TEXT COLLATE "C" NOT NULL,
    recipient_digest TEXT COLLATE "C",
    CHECK (recipient_digest IS NULL OR (recipient_digest ~ '^sha256:[0-9a-f]{64}$')),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_model_profile_revisions(revision)
);

CREATE TABLE managed_input_text_blocks (
    object_id TEXT COLLATE "C" NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 64),
    block_text TEXT NOT NULL,
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES managed_input_commands(object_id) ON DELETE CASCADE,
    CHECK (octet_length(block_text) BETWEEN 1 AND 16384)
);

CREATE TABLE managed_input_attachments (
    object_id TEXT COLLATE "C" NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 8),
    artifact_version_id TEXT COLLATE "C" NOT NULL,
    display_name TEXT COLLATE "C" NOT NULL CHECK (octet_length(display_name) BETWEEN 1 AND 255),
    media_type TEXT COLLATE "C" NOT NULL CHECK (octet_length(media_type) BETWEEN 1 AND 127),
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

ALTER TABLE conversation_pending_inputs ADD CONSTRAINT pending_input_content_fk
    FOREIGN KEY(input_id,command_object_id)
    REFERENCES structured_content_references(brane_id,object_id);

CREATE TABLE personal_steering_commands (
    object_id VARCHAR(64) COLLATE "C" PRIMARY KEY NOT NULL,
    command_text TEXT NOT NULL,
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    authority_scope VARCHAR(512) COLLATE "C" CHECK (octet_length(authority_scope) BETWEEN 1 AND 512),
    shell_origin VARCHAR(2048) COLLATE "C" CHECK (octet_length(shell_origin) BETWEEN 1 AND 2048),
    presenter_session_id VARCHAR(36) COLLATE "C" CHECK (octet_length(presenter_session_id)=36),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE,
    CHECK (
        (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL)
        OR (surface_present=1 AND authority_scope IS NOT NULL AND shell_origin IS NOT NULL
            AND presenter_session_id IS NOT NULL)
    ),
    CHECK (octet_length(command_text) BETWEEN 1 AND 16384)
);

CREATE TABLE captured_sequential_profile_revisions (
    revision TEXT COLLATE "C" PRIMARY KEY NOT NULL CHECK (revision ~ '^rev_[0-9a-f]{32}$'),
    preset_id TEXT COLLATE "C" NOT NULL,
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE,
    FOREIGN KEY (preset_id) REFERENCES agent_run_sequential_composition_presets(preset_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE TABLE routing_profile_candidates (
    profile_id TEXT COLLATE "C" NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    alias TEXT COLLATE "C" NOT NULL CHECK (octet_length(alias) BETWEEN 1 AND 64),
    model_revision TEXT COLLATE "C",
    sequential_revision TEXT COLLATE "C",
    description TEXT COLLATE "C" NOT NULL CHECK (octet_length(description)<=4096),
    PRIMARY KEY (profile_id,position),
    UNIQUE (profile_id,alias),
    FOREIGN KEY (profile_id) REFERENCES routing_profiles(profile_id) ON DELETE CASCADE,
    FOREIGN KEY (model_revision) REFERENCES captured_model_profile_revisions(revision),
    FOREIGN KEY (sequential_revision) REFERENCES captured_sequential_profile_revisions(revision),
    CHECK ((model_revision IS NOT NULL AND sequential_revision IS NULL)
        OR (model_revision IS NULL AND sequential_revision IS NOT NULL))
);

CREATE TABLE routing_profile_fallbacks (
    profile_id TEXT COLLATE "C" PRIMARY KEY,
    alias TEXT COLLATE "C" NOT NULL,
    FOREIGN KEY (profile_id,alias) REFERENCES routing_profile_candidates(profile_id,alias) ON DELETE CASCADE
);

CREATE TABLE personal_command_kinds (
    object_id TEXT COLLATE "C" PRIMARY KEY NOT NULL,
    command_kind TEXT COLLATE "C" NOT NULL CHECK (command_kind IN ('ordinary_text','ordinary','function_tools','routing')),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE
);

CREATE TABLE scheduled_definition_metadata (
    object_id TEXT COLLATE "C" PRIMARY KEY NOT NULL,
    title TEXT COLLATE "C" NOT NULL CHECK (length(title) BETWEEN 1 AND 160 AND length(btrim(title))>0),
    provider_id TEXT COLLATE "C" NOT NULL CHECK (length(provider_id) BETWEEN 1 AND 255 AND length(btrim(provider_id))>0),
    conversation_mode TEXT COLLATE "C" NOT NULL CHECK (conversation_mode IN ('new','reuse')),
    frequency TEXT COLLATE "C" NOT NULL CHECK (frequency IN ('once','hourly','daily','weekly','monthly')),
    timezone TEXT COLLATE "C" NOT NULL CHECK (length(timezone) BETWEEN 1 AND 100 AND length(btrim(timezone))>0),
    hour INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
    minute INTEGER NOT NULL CHECK (minute BETWEEN 0 AND 59),
    weekday INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
    monthday INTEGER NOT NULL CHECK (monthday BETWEEN 1 AND 31),
    once_at TEXT COLLATE "C",
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK ((frequency='once' AND once_at IS NOT NULL AND once_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$')
        OR (frequency<>'once' AND once_at IS NULL))
);

ALTER TABLE scheduled_task_definitions ADD CONSTRAINT scheduled_definition_metadata_fk
    FOREIGN KEY(content_object_id) REFERENCES scheduled_definition_metadata(object_id);

CREATE TABLE personal_ordinary_commands (
    object_id TEXT COLLATE "C" PRIMARY KEY NOT NULL,
    profile_revision TEXT COLLATE "C" NOT NULL,
    model_id TEXT COLLATE "C" CHECK (octet_length(model_id) BETWEEN 1 AND 1020 AND length(model_id) BETWEEN 1 AND 255),
    model_id_present INTEGER NOT NULL CHECK (model_id_present IN (0,1)),
    attachments_present INTEGER NOT NULL CHECK (attachments_present IN (0,1)),
    attachment_egress_confirmed_present INTEGER NOT NULL CHECK (attachment_egress_confirmed_present IN (0,1)),
    sequential_preset_id_present INTEGER NOT NULL CHECK (sequential_preset_id_present IN (0,1)),
    sequential_preset_revision_present INTEGER NOT NULL CHECK (sequential_preset_revision_present IN (0,1)),
    run_defaults_present INTEGER NOT NULL CHECK (run_defaults_present IN (0,1)),
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    authority_scope TEXT COLLATE "C" CHECK (octet_length(authority_scope) BETWEEN 1 AND 512),
    shell_origin TEXT COLLATE "C" CHECK (octet_length(shell_origin) BETWEEN 1 AND 2048),
    presenter_session_id TEXT COLLATE "C" CHECK (octet_length(presenter_session_id)=36),
    sequential_revision TEXT COLLATE "C",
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
    object_id TEXT COLLATE "C" NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    block_text TEXT NOT NULL,
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK (octet_length(block_text) BETWEEN 1 AND 16384)
);

CREATE INDEX personal_ordinary_commands_profile_idx ON personal_ordinary_commands(profile_revision);

CREATE TABLE personal_command_run_defaults (
    object_id TEXT COLLATE "C" PRIMARY KEY NOT NULL,
    computer_allowance BIGINT NOT NULL CHECK (computer_allowance BETWEEN 1 AND 9007199254740991),
    delegation_lifetime_seconds BIGINT NOT NULL CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991),
    response_operators_present INTEGER NOT NULL CHECK (response_operators_present IN (0,1)),
    FOREIGN KEY (object_id) REFERENCES personal_ordinary_commands(object_id) ON DELETE CASCADE
);

CREATE TABLE personal_command_response_operators (
    object_id TEXT COLLATE "C" NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    provider_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(provider_id) BETWEEN 1 AND 255),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_command_run_defaults(object_id) ON DELETE CASCADE
);

CREATE TABLE personal_command_attachments (
    object_id TEXT COLLATE "C" NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 8),
    artifact_version_id TEXT COLLATE "C" NOT NULL,
    display_name TEXT COLLATE "C" NOT NULL CHECK (octet_length(display_name) BETWEEN 1 AND 255),
    media_type TEXT COLLATE "C" NOT NULL CHECK (octet_length(media_type) BETWEEN 1 AND 127),
    PRIMARY KEY (object_id,position),
    UNIQUE (object_id,artifact_version_id),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_version_id) REFERENCES captured_artifact_versions(artifact_version_id)
);

CREATE INDEX captured_sequential_profile_preset_idx ON captured_sequential_profile_revisions(preset_id);

CREATE INDEX personal_command_sequential_idx ON personal_ordinary_commands(sequential_revision);

CREATE INDEX personal_command_artifact_idx ON personal_command_attachments(artifact_version_id);

CREATE TABLE captured_tool_binding_references (
    binding_digest TEXT COLLATE "C" PRIMARY KEY NOT NULL CHECK (binding_digest ~ '^sha256:[0-9a-f]{64}$'),
    binding_id TEXT COLLATE "C" NOT NULL CHECK (binding_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
    source_event_id TEXT COLLATE "C" NOT NULL,
    binding_position INTEGER NOT NULL CHECK (binding_position BETWEEN 1 AND 32),
    UNIQUE (source_event_id,binding_position),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE TABLE captured_routing_profile_revisions (
    revision TEXT COLLATE "C" PRIMARY KEY NOT NULL CHECK (revision ~ '^rev_[0-9a-f]{32}$'),
    profile_id TEXT COLLATE "C" NOT NULL,
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE,
    FOREIGN KEY (profile_id) REFERENCES routing_profiles(profile_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE TABLE personal_execution_controls (
    object_id TEXT COLLATE "C" NOT NULL,
    computer_allowance BIGINT NOT NULL CHECK (computer_allowance BETWEEN 1 AND 9007199254740991),
    delegation_lifetime_seconds BIGINT NOT NULL CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991),
    attachments_present INTEGER NOT NULL CHECK (attachments_present IN (0,1)),
    attachment_egress_confirmed_present INTEGER NOT NULL CHECK (attachment_egress_confirmed_present IN (0,1)),
    read_requests_present INTEGER NOT NULL CHECK (read_requests_present IN (0,1)),
    response_construction_present INTEGER NOT NULL CHECK (response_construction_present IN (0,1)),
    surface_present INTEGER NOT NULL CHECK (surface_present IN (0,1)),
    attachment_egress_confirmed INTEGER NOT NULL CHECK (attachment_egress_confirmed IN (0,1)),
    response_selection_present INTEGER NOT NULL CHECK (response_selection_present IN (0,1)),
    authority_scope TEXT COLLATE "C" CHECK (octet_length(authority_scope) BETWEEN 1 AND 512),
    shell_origin TEXT COLLATE "C" CHECK (octet_length(shell_origin) BETWEEN 1 AND 2048),
    presenter_session_id TEXT COLLATE "C" CHECK (octet_length(presenter_session_id)=36),
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK (attachment_egress_confirmed=0 OR (attachments_present=1 AND attachment_egress_confirmed_present=1)),
    CHECK (response_selection_present=0 OR response_construction_present=1),
    CHECK (surface_present=1 OR (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL))
);

CREATE TABLE personal_tool_commands (
    object_id TEXT COLLATE "C" NOT NULL,
    profile_revision TEXT COLLATE "C" NOT NULL,
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_sequential_profile_revisions(revision)
);

CREATE TABLE personal_router_commands (
    object_id TEXT COLLATE "C" NOT NULL,
    profile_revision TEXT COLLATE "C" NOT NULL,
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_routing_profile_revisions(revision)
);

CREATE TABLE personal_execution_read_requests (
    object_id TEXT COLLATE "C" NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    maximum_call_count INTEGER NOT NULL CHECK (maximum_call_count BETWEEN 1 AND 32),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE
);

CREATE TABLE personal_execution_read_bindings (
    object_id TEXT COLLATE "C" NOT NULL,
    request_position INTEGER NOT NULL CHECK (request_position BETWEEN 1 AND 32),
    binding_digest TEXT COLLATE "C" NOT NULL,
    PRIMARY KEY (object_id,request_position,binding_digest),
    FOREIGN KEY (object_id,request_position) REFERENCES personal_execution_read_requests(object_id,position) ON DELETE CASCADE,
    FOREIGN KEY (binding_digest) REFERENCES captured_tool_binding_references(binding_digest)
);

CREATE TABLE personal_execution_read_arguments (
    object_id TEXT COLLATE "C" NOT NULL,
    request_position INTEGER NOT NULL CHECK (request_position BETWEEN 1 AND 32),
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    arguments_json TEXT NOT NULL CHECK (json_typeof(arguments_json::json)='object' AND octet_length(arguments_json) BETWEEN 2 AND 131072),
    PRIMARY KEY (object_id,request_position,position),
    FOREIGN KEY (object_id,request_position) REFERENCES personal_execution_read_requests(object_id,position) ON DELETE CASCADE
);

CREATE TABLE personal_execution_response_operators (
    object_id TEXT COLLATE "C" NOT NULL,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 32),
    provider_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(provider_id) BETWEEN 1 AND 255),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE
);

CREATE INDEX personal_tool_profile_idx ON personal_tool_commands(profile_revision);

CREATE INDEX personal_tool_read_binding_idx ON personal_execution_read_bindings(binding_digest);

CREATE INDEX personal_router_profile_idx ON personal_router_commands(profile_revision);

CREATE INDEX captured_router_profile_idx ON captured_routing_profile_revisions(profile_id);

ALTER TABLE conversation_relevance_messages ADD CONSTRAINT relevance_message_content_key UNIQUE(message_id,content_object_id);

CREATE TABLE relevance_native_vector_layouts (
    job_id TEXT COLLATE "C" PRIMARY KEY REFERENCES relevance_host_projection_coordination(job_id),
    request_digest TEXT COLLATE "C" NOT NULL CHECK(request_digest ~ '^sha256:[0-9a-f]{64}$')
);

CREATE TABLE relevance_native_vector_steps (
    job_id TEXT COLLATE "C" NOT NULL REFERENCES relevance_native_vector_layouts(job_id),
    step TEXT COLLATE "C" NOT NULL CHECK(step IN ('table','grant','index','retire')),
    intent_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id TEXT COLLATE "C" UNIQUE REFERENCES events(id),
    PRIMARY KEY(job_id,step),
    CHECK(completion_event_id IS NULL OR completion_event_id<>intent_event_id)
);

CREATE TABLE relevance_vector_spaces (
    space_digest TEXT COLLATE "C" PRIMARY KEY NOT NULL,
    provider_id TEXT COLLATE "C" NOT NULL,
    provider_plugin_id TEXT COLLATE "C" NOT NULL,
    provider_artifact_digest TEXT COLLATE "C" NOT NULL,
    model_id TEXT COLLATE "C" NOT NULL,
    revision_kind TEXT COLLATE "C" NOT NULL,
    revision_id TEXT COLLATE "C" NOT NULL,
    dimensions INTEGER NOT NULL,
    query_preprocessing_id TEXT COLLATE "C" NOT NULL,
    document_preprocessing_id TEXT COLLATE "C" NOT NULL,
    normalization TEXT COLLATE "C" NOT NULL,
    CHECK (dimensions BETWEEN 1 AND 8192),
    CHECK (revision_kind IN ('immutable','provider_managed')),
    CHECK (normalization IN ('none','unit_l2'))
);

CREATE TABLE relevance_vector_generations (
    job_id TEXT COLLATE "C" PRIMARY KEY NOT NULL,
    space_digest TEXT COLLATE "C" NOT NULL,
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY (space_digest) REFERENCES relevance_vector_spaces(space_digest)
);

CREATE TABLE relevance_vector_message_versions (
    message_id TEXT COLLATE "C" PRIMARY KEY NOT NULL,
    content_object_id TEXT COLLATE "C" NOT NULL,
    FOREIGN KEY (message_id,content_object_id) REFERENCES conversation_relevance_messages(message_id,content_object_id),
    FOREIGN KEY (message_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE
);

CREATE TABLE relevance_message_vectors (
    job_id TEXT COLLATE "C" NOT NULL,
    message_id TEXT COLLATE "C" NOT NULL,
    vector_data BYTEA NOT NULL,
    PRIMARY KEY (job_id,message_id),
    FOREIGN KEY (job_id) REFERENCES relevance_vector_generations(job_id),
    FOREIGN KEY (message_id) REFERENCES relevance_vector_message_versions(message_id) ON DELETE CASCADE
);

CREATE INDEX relevance_message_vector_source ON relevance_message_vectors(message_id);

CREATE FUNCTION relevance_vector_no_update() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Vector projection facts are immutable'; END; $$;

CREATE TRIGGER relevance_vector_immutable_0 BEFORE UPDATE ON relevance_vector_spaces FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER relevance_vector_immutable_1 BEFORE UPDATE ON relevance_vector_generations FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER relevance_vector_immutable_2 BEFORE UPDATE ON relevance_vector_message_versions FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER relevance_vector_immutable_3 BEFORE UPDATE ON relevance_message_vectors FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE FUNCTION relevance_vector_dimensions() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM relevance_vector_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=NEW.job_id AND octet_length(NEW.vector_data)=s.dimensions*4) THEN
        RAISE EXCEPTION 'Vector dimensions differ';
    END IF; RETURN NEW; END; $$;

CREATE TRIGGER relevance_vector_dimensions BEFORE INSERT ON relevance_message_vectors FOR EACH ROW EXECUTE FUNCTION relevance_vector_dimensions();

CREATE TABLE relevance_message_lexical_terms (
    job_id TEXT COLLATE "C" NOT NULL,
    message_id TEXT COLLATE "C" NOT NULL,
    token TEXT COLLATE "C" NOT NULL,
    term_count INTEGER NOT NULL,
    PRIMARY KEY (job_id,message_id,token),
    FOREIGN KEY (job_id,message_id) REFERENCES relevance_message_vectors(job_id,message_id) ON DELETE CASCADE,
    CHECK (length(token)=26 AND token ~ '^[ub]:[0-9a-f]{24}$'),
    CHECK (term_count BETWEEN 1 AND 32768)
);

CREATE TRIGGER relevance_lexical_immutable BEFORE UPDATE ON relevance_message_lexical_terms FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TABLE relevance_projection_operation_journal (
    operation_id TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    job_id TEXT COLLATE "C" NOT NULL,
    operation_digest TEXT COLLATE "C" NOT NULL UNIQUE,
    operation_kind TEXT COLLATE "C" NOT NULL,
    opening_acquisition_generation BIGINT NOT NULL,
    opening_checkpoint_revision BIGINT NOT NULL,
    opening_target_revision BIGINT NOT NULL,
    target_corpus_revision BIGINT NOT NULL,
    from_revision BIGINT NOT NULL,
    through_revision BIGINT NOT NULL,
    batch_digest TEXT COLLATE "C",
    opened_at TEXT COLLATE "C" NOT NULL,
    execute_request_digest TEXT COLLATE "C",
    recovery_request_digest TEXT COLLATE "C",
    state TEXT COLLATE "C" NOT NULL,
    embedding_was_dispatched BIGINT NOT NULL,
    revision BIGINT NOT NULL,
    response_payload TEXT,
    UNIQUE (job_id,operation_id),
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    CHECK (operation_kind IN ('seed','apply','finalize')),
    CHECK (opening_acquisition_generation BETWEEN 1 AND 9007199254740991),
    CHECK (opening_checkpoint_revision BETWEEN 0 AND 9007199254740991),
    CHECK (opening_target_revision BETWEEN 0 AND 9007199254740991),
    CHECK (target_corpus_revision BETWEEN 0 AND 9007199254740991),
    CHECK (from_revision BETWEEN 0 AND 9007199254740991),
    CHECK (through_revision BETWEEN 0 AND 9007199254740991),
    CHECK (revision BETWEEN 0 AND 9007199254740991),
    CHECK ((operation_kind='apply' AND batch_digest IS NOT NULL AND from_revision>=1 AND through_revision>=from_revision AND through_revision<=target_corpus_revision) OR (operation_kind='seed' AND batch_digest IS NULL AND from_revision=0) OR (operation_kind='finalize' AND batch_digest IS NULL AND from_revision=target_corpus_revision AND through_revision=target_corpus_revision)),
    CHECK (state IN ('reserved','embedding_dispatched','completed','aborted','effect_unresolved')),
    CHECK (embedding_was_dispatched IN (0,1)),
    CHECK (operation_kind='apply' OR embedding_was_dispatched=0),
    CHECK (state NOT IN ('reserved','aborted') OR embedding_was_dispatched=0),
    CHECK (state<>'embedding_dispatched' OR embedding_was_dispatched=1),
    CHECK (state IN ('aborted','effect_unresolved') OR execute_request_digest IS NOT NULL),
    CHECK ((state IN ('aborted','effect_unresolved') AND recovery_request_digest IS NOT NULL) OR (state NOT IN ('aborted','effect_unresolved') AND recovery_request_digest IS NULL)),
    CHECK ((state IN ('reserved','embedding_dispatched') AND response_payload IS NULL) OR (state IN ('completed','aborted','effect_unresolved') AND response_payload IS NOT NULL)),
    CHECK (response_payload IS NULL OR (jsonb_typeof(response_payload::jsonb)='object' AND length(response_payload)<=65536))
);

CREATE FUNCTION relevance_journal_guard() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Projection journal history is retained'; END IF; IF (OLD.operation_id<>NEW.operation_id OR OLD.job_id<>NEW.job_id OR OLD.operation_digest<>NEW.operation_digest OR OLD.operation_kind<>NEW.operation_kind OR OLD.opening_acquisition_generation<>NEW.opening_acquisition_generation OR OLD.opening_checkpoint_revision<>NEW.opening_checkpoint_revision OR OLD.opening_target_revision<>NEW.opening_target_revision OR OLD.target_corpus_revision<>NEW.target_corpus_revision OR OLD.from_revision<>NEW.from_revision OR OLD.through_revision<>NEW.through_revision OR COALESCE(OLD.batch_digest,'-')<>COALESCE(NEW.batch_digest,'-') OR OLD.opened_at<>NEW.opened_at OR COALESCE(OLD.execute_request_digest,'-')<>COALESCE(NEW.execute_request_digest,'-') OR NEW.revision<>OLD.revision+1 OR NOT ((OLD.state='reserved' AND NEW.state IN ('embedding_dispatched','completed','aborted','effect_unresolved')) OR (OLD.state='embedding_dispatched' AND NEW.state IN ('completed','effect_unresolved'))) OR (NEW.state<>'embedding_dispatched' AND NEW.embedding_was_dispatched<>OLD.embedding_was_dispatched)) THEN RAISE EXCEPTION 'Projection journal transition conflicts'; END IF; RETURN NEW; END; $$;

CREATE TRIGGER relevance_journal_guard BEFORE UPDATE OR DELETE ON relevance_projection_operation_journal FOR EACH ROW EXECUTE FUNCTION relevance_journal_guard();

CREATE TABLE relevance_projection_retirements (
    job_id TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    request_digest TEXT COLLATE "C" NOT NULL,
    FOREIGN KEY(job_id) REFERENCES relevance_host_projection_coordination(job_id),
    CHECK(request_digest ~ '^sha256:[0-9a-f]{64}$')
);

CREATE FUNCTION relevance_retirement_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Projection retirement history is immutable'; END; $$;

CREATE TRIGGER relevance_retirement_guard BEFORE UPDATE OR DELETE ON relevance_projection_retirements
FOR EACH ROW EXECUTE FUNCTION relevance_retirement_guard();

CREATE TABLE relevance_projection_generations (
    job_id TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    base_job_id TEXT COLLATE "C",
    created_operation_id TEXT COLLATE "C" NOT NULL,
    last_operation_id TEXT COLLATE "C" NOT NULL,
    state TEXT COLLATE "C" NOT NULL,
    indexed_through_revision BIGINT NOT NULL,
    inherited_state_materialized BIGINT NOT NULL,
    revision BIGINT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY (base_job_id) REFERENCES relevance_projection_generations(job_id),
    FOREIGN KEY (job_id,created_operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id),
    FOREIGN KEY (job_id,last_operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id),
    CHECK (base_job_id IS NULL OR base_job_id<>job_id),
    CHECK (state IN ('building','ready','abandoned')),
    CHECK (indexed_through_revision BETWEEN 0 AND 9007199254740991),
    CHECK (revision BETWEEN 0 AND 9007199254740991),
    CHECK (inherited_state_materialized IN (0,1)),
    CHECK (base_job_id IS NOT NULL OR inherited_state_materialized=0)
);

CREATE FUNCTION relevance_generation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Projection generation history is retained'; END IF;
    IF (OLD.job_id<>NEW.job_id
    OR COALESCE(OLD.base_job_id,'-')<>COALESCE(NEW.base_job_id,'-')
    OR OLD.created_operation_id<>NEW.created_operation_id
    OR (OLD.state<>'building' AND NOT (OLD.state='ready' AND NEW.state='abandoned'
        AND EXISTS (SELECT 1 FROM relevance_projection_retirements r WHERE r.job_id=OLD.job_id)))
    OR NEW.revision<>OLD.revision+1
    OR NEW.indexed_through_revision<OLD.indexed_through_revision
    OR NEW.inherited_state_materialized<OLD.inherited_state_materialized) THEN RAISE EXCEPTION 'Projection generation transition conflicts'; END IF;
    RETURN NEW;
END; $$;

CREATE TRIGGER relevance_generation_guard BEFORE UPDATE OR DELETE ON relevance_projection_generations
FOR EACH ROW EXECUTE FUNCTION relevance_generation_guard();

CREATE TABLE relevance_vector_facets (
    facet_digest TEXT COLLATE "C" PRIMARY KEY NOT NULL,
    source_plugin_id TEXT COLLATE "C" NOT NULL,
    facet_id TEXT COLLATE "C" NOT NULL,
    CHECK(facet_digest ~ '^sha256:[0-9a-f]{64}$')
);

CREATE TABLE relevance_vector_generation_facets (
    job_id TEXT COLLATE "C" NOT NULL,
    facet_digest TEXT COLLATE "C" NOT NULL,
    PRIMARY KEY(job_id,facet_digest),
    FOREIGN KEY(job_id) REFERENCES relevance_vector_generations(job_id),
    FOREIGN KEY(facet_digest) REFERENCES relevance_vector_facets(facet_digest)
);

CREATE TABLE relevance_vector_record_versions (
    version_id TEXT COLLATE "C" PRIMARY KEY NOT NULL,
    record_id TEXT COLLATE "C" NOT NULL,
    content_object_id TEXT COLLATE "C" NOT NULL,
    FOREIGN KEY(record_id) REFERENCES branes(id),
    FOREIGN KEY(version_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE,
    CHECK(version_id<>record_id)
);

CREATE TABLE relevance_record_vectors (
    job_id TEXT COLLATE "C" NOT NULL,
    version_id TEXT COLLATE "C" NOT NULL,
    facet_digest TEXT COLLATE "C" NOT NULL,
    vector_data BYTEA NOT NULL,
    PRIMARY KEY(job_id,version_id,facet_digest),
    FOREIGN KEY(job_id,facet_digest) REFERENCES relevance_vector_generation_facets(job_id,facet_digest),
    FOREIGN KEY(version_id) REFERENCES relevance_vector_record_versions(version_id) ON DELETE CASCADE
);

CREATE TABLE relevance_record_lexical_terms (
    job_id TEXT COLLATE "C" NOT NULL,
    version_id TEXT COLLATE "C" NOT NULL,
    facet_digest TEXT COLLATE "C" NOT NULL,
    token TEXT COLLATE "C" NOT NULL,
    term_count INTEGER NOT NULL,
    PRIMARY KEY(job_id,version_id,facet_digest,token),
    FOREIGN KEY(job_id,version_id,facet_digest) REFERENCES relevance_record_vectors(job_id,version_id,facet_digest) ON DELETE CASCADE,
    CHECK(length(token)=26 AND token ~ '^[ub]:[0-9a-f]{24}$'),
    CHECK(term_count BETWEEN 1 AND 32768)
);

CREATE INDEX relevance_record_vector_source ON relevance_record_vectors(version_id);

CREATE TRIGGER relevance_record_immutable_0 BEFORE UPDATE ON relevance_vector_facets FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER relevance_record_immutable_1 BEFORE UPDATE ON relevance_vector_generation_facets FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER relevance_record_immutable_2 BEFORE UPDATE ON relevance_vector_record_versions FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER relevance_record_immutable_3 BEFORE UPDATE ON relevance_record_vectors FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER relevance_record_immutable_4 BEFORE UPDATE ON relevance_record_lexical_terms FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER relevance_record_dimensions BEFORE INSERT ON relevance_record_vectors FOR EACH ROW EXECUTE FUNCTION relevance_vector_dimensions();

CREATE TABLE memory_corpus_scopes (
    scope_key TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    plugin_id TEXT COLLATE "C" NOT NULL,
    memory_scope_id TEXT COLLATE "C" NOT NULL,
    write_revision BIGINT NOT NULL CHECK(write_revision>=0),
    UNIQUE(plugin_id,memory_scope_id)
);

CREATE TABLE memory_corpus_observations (
    scope_key TEXT COLLATE "C" NOT NULL,
    observation_id TEXT COLLATE "C" NOT NULL,
    operation_binding_digest TEXT COLLATE "C" NOT NULL,
    causal_exclusion_id TEXT COLLATE "C" NOT NULL,
    disposition TEXT COLLATE "C" NOT NULL CHECK(disposition IN ('reserved','retained','declined')),
    PRIMARY KEY(scope_key,observation_id),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
);

CREATE TABLE memory_corpus_generations (
    scope_key TEXT COLLATE "C" NOT NULL,
    generation_pin TEXT COLLATE "C" NOT NULL,
    space_digest TEXT COLLATE "C" NOT NULL,
    desired_settings_revision TEXT COLLATE "C" NOT NULL,
    origin_observation_id TEXT COLLATE "C",
    origin_job_id TEXT COLLATE "C",
    CHECK ((origin_observation_id IS NOT NULL AND origin_job_id IS NULL) OR (origin_observation_id IS NULL AND origin_job_id IS NOT NULL)),
    FOREIGN KEY(origin_job_id) REFERENCES jobs(id),
    UNIQUE(scope_key,generation_pin,origin_job_id),
    PRIMARY KEY(scope_key,generation_pin),
    FOREIGN KEY(scope_key,origin_observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(space_digest) REFERENCES relevance_vector_spaces(space_digest)
);

CREATE TABLE memory_corpus_active (
    scope_key TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    generation_pin TEXT COLLATE "C" NOT NULL,
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
);

CREATE TABLE memory_corpus_retentions (
    mutation_sequence BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    scope_key TEXT COLLATE "C" NOT NULL,
    observation_id TEXT COLLATE "C" NOT NULL,
    generation_pin TEXT COLLATE "C" NOT NULL,
    proposition_count INTEGER NOT NULL CHECK(proposition_count BETWEEN 1 AND 8),
    UNIQUE(scope_key,observation_id),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
);

CREATE TABLE memory_corpus_revisions (
    scope_key TEXT COLLATE "C" NOT NULL,
    memory_id TEXT COLLATE "C" NOT NULL,
    revision BIGINT NOT NULL CHECK(revision BETWEEN 1 AND 9007199254740991),
    observation_id TEXT COLLATE "C" NOT NULL,
    proposition_ordinal BIGINT NOT NULL CHECK(proposition_ordinal BETWEEN 0 AND 7),
    proposition_text TEXT COLLATE "C" NOT NULL,
    PRIMARY KEY(scope_key,memory_id,revision),
    UNIQUE(scope_key,observation_id,proposition_ordinal),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_retentions(scope_key,observation_id)
);

CREATE TABLE memory_corpus_items (
    scope_key TEXT COLLATE "C" NOT NULL,
    memory_id TEXT COLLATE "C" NOT NULL,
    current_revision BIGINT NOT NULL,
    PRIMARY KEY(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,current_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
);

CREATE TABLE memory_corpus_vectors (
    scope_key TEXT COLLATE "C" NOT NULL,
    generation_pin TEXT COLLATE "C" NOT NULL,
    memory_id TEXT COLLATE "C" NOT NULL,
    revision BIGINT NOT NULL,
    vector_data BYTEA NOT NULL,
    PRIMARY KEY(scope_key,generation_pin,memory_id,revision),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin),
    FOREIGN KEY(scope_key,memory_id,revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
);

CREATE INDEX memory_corpus_retention_scan ON memory_corpus_retentions(scope_key,mutation_sequence);

CREATE FUNCTION memory_corpus_dimensions() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NOT EXISTS(SELECT 1 FROM memory_corpus_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.scope_key=NEW.scope_key AND g.generation_pin=NEW.generation_pin AND octet_length(NEW.vector_data)=s.dimensions*4) THEN RAISE EXCEPTION 'Memory vector dimensions differ'; END IF; RETURN NEW; END; $$;

CREATE TRIGGER memory_corpus_dimensions BEFORE INSERT ON memory_corpus_vectors FOR EACH ROW EXECUTE FUNCTION memory_corpus_dimensions();

CREATE TRIGGER memory_corpus_immutable_0 BEFORE UPDATE ON memory_corpus_generations FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER memory_corpus_immutable_1 BEFORE UPDATE ON memory_corpus_retentions FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER memory_corpus_immutable_2 BEFORE UPDATE ON memory_corpus_revisions FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER memory_corpus_immutable_3 BEFORE UPDATE ON memory_corpus_vectors FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TABLE memory_corpus_forget_actions (
    action_key TEXT NOT NULL PRIMARY KEY,
    scope_key TEXT NOT NULL,
    action_id TEXT NOT NULL,
    memory_id TEXT NOT NULL,
    expected_revision BIGINT NOT NULL CHECK(expected_revision BETWEEN 1 AND 9007199254740991),
    outcome TEXT NOT NULL CHECK(outcome IN ('forgotten','already_forgotten','not_found','revision_conflict')),
    UNIQUE(action_key,scope_key,memory_id,expected_revision,outcome),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
);

CREATE TABLE memory_corpus_tombstones (
    scope_key TEXT NOT NULL,
    memory_id TEXT NOT NULL,
    forgotten_revision BIGINT NOT NULL,
    action_key TEXT NOT NULL UNIQUE,
    outcome TEXT NOT NULL CHECK(outcome='forgotten'),
    PRIMARY KEY(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,forgotten_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision),
    FOREIGN KEY(action_key,scope_key,memory_id,forgotten_revision,outcome) REFERENCES memory_corpus_forget_actions(action_key,scope_key,memory_id,expected_revision,outcome)
);

CREATE TABLE memory_corpus_write_fences (
    scope_key TEXT NOT NULL PRIMARY KEY,
    job_id TEXT NOT NULL UNIQUE,
    phase TEXT NOT NULL CHECK(phase IN ('building','ready')),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key),
    FOREIGN KEY(job_id) REFERENCES jobs(id)
);

CREATE TRIGGER memory_corpus_immutable_4_update BEFORE UPDATE ON memory_corpus_forget_actions FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER memory_corpus_immutable_4_delete BEFORE DELETE ON memory_corpus_forget_actions FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER memory_corpus_immutable_5_update BEFORE UPDATE ON memory_corpus_tombstones FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE TRIGGER memory_corpus_immutable_5_delete BEFORE DELETE ON memory_corpus_tombstones FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE UNIQUE INDEX memory_corpus_generation_job ON memory_corpus_generations(origin_job_id);

CREATE TABLE memory_corpus_rebuilds (
    job_id TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    scope_key TEXT COLLATE "C" NOT NULL,
    source_generation_pin TEXT COLLATE "C" NOT NULL,
    target_generation_pin TEXT COLLATE "C" NOT NULL,
    state TEXT COLLATE "C" NOT NULL CHECK(state IN ('building','ready','promoted','abandoned')),
    source_high_water BIGINT NOT NULL CHECK(source_high_water>=0),
    checkpoint_sequence BIGINT NOT NULL CHECK(checkpoint_sequence>=0),
    last_memory_id TEXT COLLATE "C",
    promotion_high_water BIGINT,
    CHECK(source_generation_pin<>target_generation_pin),
    CHECK((checkpoint_sequence=0 AND last_memory_id IS NULL) OR (checkpoint_sequence>0 AND last_memory_id IS NOT NULL)),
    CHECK((state='promoted' AND promotion_high_water IS NOT NULL AND promotion_high_water>=source_high_water AND promotion_high_water=checkpoint_sequence) OR (state<>'promoted' AND promotion_high_water IS NULL)),
    FOREIGN KEY(job_id) REFERENCES jobs(id),
    FOREIGN KEY(scope_key,source_generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin),
    FOREIGN KEY(scope_key,target_generation_pin,job_id) REFERENCES memory_corpus_generations(scope_key,generation_pin,origin_job_id),
    FOREIGN KEY(scope_key,last_memory_id) REFERENCES memory_corpus_items(scope_key,memory_id)
);

CREATE FUNCTION memory_corpus_rebuild_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Memory rebuild receipt is retained'; END IF;
    IF NEW.job_id<>OLD.job_id OR NEW.scope_key<>OLD.scope_key OR NEW.source_generation_pin<>OLD.source_generation_pin OR NEW.target_generation_pin<>OLD.target_generation_pin OR NEW.source_high_water<>OLD.source_high_water OR OLD.state IN ('promoted','abandoned') OR NOT ((OLD.state='building' AND NEW.state IN ('building','ready','abandoned')) OR (OLD.state='ready' AND NEW.state IN ('promoted','abandoned'))) OR NEW.checkpoint_sequence<OLD.checkpoint_sequence OR (OLD.state='ready' AND (NEW.checkpoint_sequence<>OLD.checkpoint_sequence OR COALESCE(NEW.last_memory_id,'-')<>COALESCE(OLD.last_memory_id,'-'))) OR (NEW.checkpoint_sequence=OLD.checkpoint_sequence AND OLD.last_memory_id IS NOT NULL AND (NEW.last_memory_id IS NULL OR NEW.last_memory_id<OLD.last_memory_id)) THEN RAISE EXCEPTION 'Memory rebuild transition conflicts'; END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER memory_corpus_rebuild_guard BEFORE UPDATE OR DELETE ON memory_corpus_rebuilds FOR EACH ROW EXECUTE FUNCTION memory_corpus_rebuild_guard_fn();

CREATE TABLE memory_native_vector_layouts (
    job_id TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    request_digest TEXT COLLATE "C" NOT NULL,
    FOREIGN KEY(job_id) REFERENCES memory_revectorization_job_authorizations(job_id),
    FOREIGN KEY(job_id) REFERENCES memory_corpus_rebuilds(job_id),
    CHECK(request_digest ~ '^sha256:[0-9a-f]{64}$')
);

CREATE TABLE memory_native_vector_steps (
    job_id TEXT COLLATE "C" NOT NULL,
    step TEXT COLLATE "C" NOT NULL CHECK(step IN ('table','grant','index')),
    intent_event_id TEXT COLLATE "C" NOT NULL UNIQUE,
    completion_event_id TEXT COLLATE "C" UNIQUE,
    PRIMARY KEY(job_id,step),
    FOREIGN KEY(job_id) REFERENCES memory_native_vector_layouts(job_id),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(completion_event_id) REFERENCES events(id),
    CHECK(completion_event_id IS NULL OR completion_event_id<>intent_event_id)
);

CREATE TABLE memory_initial_vector_origins (
    operation_id TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    intent_event_id TEXT COLLATE "C" NOT NULL UNIQUE,
    scope_key TEXT COLLATE "C" NOT NULL,
    observation_id TEXT COLLATE "C" NOT NULL,
    generation_pin TEXT COLLATE "C" NOT NULL,
    space_digest TEXT COLLATE "C" NOT NULL,
    desired_settings_revision TEXT COLLATE "C" NOT NULL,
    UNIQUE(scope_key,observation_id),
    UNIQUE(scope_key,generation_pin),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(space_digest) REFERENCES relevance_vector_spaces(space_digest)
);

CREATE TABLE memory_initial_vector_layouts (
    operation_id TEXT COLLATE "C" NOT NULL PRIMARY KEY,
    request_digest TEXT COLLATE "C" NOT NULL,
    FOREIGN KEY(operation_id) REFERENCES memory_initial_vector_origins(operation_id),
    CHECK(request_digest ~ '^sha256:[0-9a-f]{64}$')
);

CREATE TABLE memory_initial_vector_steps (
    operation_id TEXT COLLATE "C" NOT NULL,
    step TEXT COLLATE "C" NOT NULL CHECK(step IN ('table','grant','index')),
    intent_event_id TEXT COLLATE "C" NOT NULL UNIQUE,
    completion_event_id TEXT COLLATE "C" UNIQUE,
    PRIMARY KEY(operation_id,step),
    FOREIGN KEY(operation_id) REFERENCES memory_initial_vector_layouts(operation_id),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(completion_event_id) REFERENCES events(id),
    CHECK(completion_event_id IS NULL OR completion_event_id<>intent_event_id)
);

CREATE TABLE plugin_record_field_layouts (
    layout_digest TEXT PRIMARY KEY NOT NULL,
    declaring_plugin_id TEXT NOT NULL,
    record_type_id TEXT NOT NULL,
    declaration_digest TEXT NOT NULL,
    compiler_id TEXT NOT NULL,
    root_table TEXT NOT NULL UNIQUE,
    runtime_user TEXT NOT NULL,
    catalog_digest TEXT,
    layout_brane_id TEXT NOT NULL UNIQUE REFERENCES branes(id),
    intent_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id TEXT UNIQUE REFERENCES events(id),
    CHECK ((catalog_digest IS NULL) = (completion_event_id IS NULL)),
    UNIQUE (declaring_plugin_id, record_type_id, compiler_id)
);

CREATE TABLE plugin_record_field_objects (
    layout_digest TEXT NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    object_name TEXT NOT NULL UNIQUE,
    object_kind TEXT NOT NULL CHECK (object_kind IN ('table','trigger','function')),
    definition_digest TEXT NOT NULL,
    PRIMARY KEY (layout_digest, ordinal)
);

CREATE TABLE plugin_record_schema_preparations (
    request_digest TEXT PRIMARY KEY NOT NULL,
    declaring_plugin_id TEXT NOT NULL,
    plugin_version TEXT NOT NULL,
    manifest_digest TEXT NOT NULL,
    runtime_artifact_revision TEXT,
    runtime_user TEXT NOT NULL,
    preparation_brane_id TEXT NOT NULL UNIQUE REFERENCES branes(id),
    intent_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id TEXT UNIQUE REFERENCES events(id)
);

CREATE TABLE plugin_record_preparation_layouts (
    request_digest TEXT NOT NULL REFERENCES plugin_record_schema_preparations(request_digest),
    layout_digest TEXT NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    PRIMARY KEY (request_digest, layout_digest),
    UNIQUE (request_digest, ordinal)
);
