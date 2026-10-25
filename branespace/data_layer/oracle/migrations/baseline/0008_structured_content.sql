CREATE TABLE structured_content_objects (
    object_id VARCHAR2(64 CHAR) PRIMARY KEY CHECK (REGEXP_LIKE(object_id,'^[0-9a-f]{64}$','c')),
    size_bytes NUMBER(19) NOT NULL CHECK (size_bytes>0),
    payload_text CLOB NOT NULL CHECK (payload_text IS JSON STRICT)
)
/
CREATE TABLE structured_content_references (
    brane_id VARCHAR2(512 CHAR) NOT NULL REFERENCES branes(id),
    object_id VARCHAR2(64 CHAR) NOT NULL REFERENCES structured_content_objects(object_id),
    schema_id VARCHAR2(512 CHAR) NOT NULL CHECK (schema_id=TRIM(schema_id)),
    PRIMARY KEY (brane_id,object_id)
)
/
CREATE INDEX structured_content_ref_object ON structured_content_references(object_id)
/
-- A Core-local current version retains its exact database-owned document.
ALTER TABLE plugin_domain_record_current ADD CONSTRAINT domain_record_content_fk
    FOREIGN KEY (current_version_brane_id,content_object_id)
    REFERENCES structured_content_references(brane_id,object_id)
/
CREATE TRIGGER structured_content_no_update BEFORE UPDATE ON structured_content_objects
BEGIN
    RAISE_APPLICATION_ERROR(-20024,'Structured content is immutable');
END;
/
CREATE TRIGGER structured_content_ref_no_upd BEFORE UPDATE ON structured_content_references
BEGIN
    RAISE_APPLICATION_ERROR(-20024,'Structured content reference is immutable');
END;
/
CREATE TRIGGER structured_content_prune FOR DELETE ON structured_content_references
COMPOUND TRIGGER
    TYPE ObjectIds IS TABLE OF VARCHAR2(64 CHAR);
    removed ObjectIds := ObjectIds();
    AFTER EACH ROW IS
    BEGIN
        removed.EXTEND;
        removed(removed.LAST) := :OLD.object_id;
    END AFTER EACH ROW;
    AFTER STATEMENT IS
    BEGIN
        FORALL i IN 1..removed.COUNT
            DELETE FROM structured_content_objects WHERE object_id=removed(i)
                AND NOT EXISTS (
                    SELECT 1 FROM structured_content_references WHERE object_id=removed(i)
                );
    END AFTER STATEMENT;
END;
/
-- Installed after the fresh schema has created both parent tables.
ALTER TABLE scheduled_task_definitions ADD CONSTRAINT scheduled_definition_content_fk
    FOREIGN KEY(schedule_id, content_object_id)
    REFERENCES structured_content_references(brane_id, object_id)
/
-- Normalized managed command projections in the selected database.
CREATE TABLE captured_model_profile_revisions (
    revision VARCHAR2(36 BYTE) PRIMARY KEY NOT NULL CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    preset_id VARCHAR2(39 BYTE) NOT NULL,
    source_event_id VARCHAR2(512 BYTE) NOT NULL UNIQUE,
    display_name VARCHAR2(128 BYTE) NOT NULL CHECK (LENGTHB(display_name) BETWEEN 1 AND 128),
    agent_provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(agent_provider_id) BETWEEN 1 AND 255),
    agent_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(agent_provider_plugin_id) BETWEEN 1 AND 255),
    model_provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(model_provider_id) BETWEEN 1 AND 255),
    model_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(model_provider_plugin_id) BETWEEN 1 AND 255),
    model_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(model_id) BETWEEN 1 AND 255),
    FOREIGN KEY (preset_id) REFERENCES agent_run_model_only_composition_presets(preset_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE TABLE captured_file_objects (
    object_id VARCHAR2(64 BYTE) PRIMARY KEY NOT NULL CHECK (REGEXP_LIKE(object_id,'^[0-9a-f]{64}$','c')),
    size_bytes NUMBER(19) NOT NULL CHECK (size_bytes BETWEEN 0 AND 16777216)
)
/
CREATE TABLE captured_artifact_versions (
    artifact_version_id VARCHAR2(512 BYTE) PRIMARY KEY NOT NULL,
    artifact_id VARCHAR2(512 BYTE) NOT NULL,
    content_object_id VARCHAR2(64 BYTE) NOT NULL,
    FOREIGN KEY (artifact_version_id) REFERENCES branes(id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_id) REFERENCES branes(id),
    FOREIGN KEY (content_object_id) REFERENCES captured_file_objects(object_id)
)
/
CREATE TABLE managed_input_commands (
    object_id VARCHAR2(64 BYTE) PRIMARY KEY NOT NULL,
    profile_revision VARCHAR2(36 BYTE) NOT NULL,
    recipient_digest VARCHAR2(71 BYTE),
    CHECK (recipient_digest IS NULL OR (REGEXP_LIKE(recipient_digest,'^sha256:[0-9a-f]{64}$','c'))),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_model_profile_revisions(revision)
)
/
CREATE TABLE managed_input_text_blocks (
    object_id VARCHAR2(64 BYTE) NOT NULL,
    position NUMBER(2) NOT NULL CHECK (position BETWEEN 1 AND 64),
    block_text CLOB NOT NULL,
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES managed_input_commands(object_id) ON DELETE CASCADE
)
/
CREATE TABLE managed_input_attachments (
    object_id VARCHAR2(64 BYTE) NOT NULL,
    position NUMBER(2) NOT NULL CHECK (position BETWEEN 1 AND 8),
    artifact_version_id VARCHAR2(512 BYTE) NOT NULL,
    display_name VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(display_name) BETWEEN 1 AND 255),
    media_type VARCHAR2(127 BYTE) NOT NULL CHECK (LENGTHB(media_type) BETWEEN 1 AND 127),
    PRIMARY KEY (object_id,position),
    UNIQUE (object_id,artifact_version_id),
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
CREATE TRIGGER managed_input_text_bound BEFORE INSERT OR UPDATE ON managed_input_text_blocks
FOR EACH ROW
BEGIN
    IF DBMS_LOB.GETLENGTH(:NEW.block_text) NOT BETWEEN 1 AND 16384 THEN
        RAISE_APPLICATION_ERROR(-20025, 'Managed command text exceeds its bound');
    END IF;
END;
/
-- Fresh schema: a current input must retain content under its own identity.
ALTER TABLE conversation_pending_inputs ADD CONSTRAINT pending_input_content_fk
    FOREIGN KEY(input_id,command_object_id)
    REFERENCES structured_content_references(brane_id,object_id)
/
-- Steering is an exact relational command, not a JSON read model.
CREATE TABLE personal_steering_commands (
    object_id VARCHAR2(64 BYTE) PRIMARY KEY NOT NULL,
    command_text CLOB NOT NULL,
    surface_present NUMBER(1) NOT NULL CHECK (surface_present IN (0,1)),
    authority_scope VARCHAR2(512 BYTE) CHECK (LENGTHB(authority_scope) BETWEEN 1 AND 512),
    shell_origin VARCHAR2(2048 BYTE) CHECK (LENGTHB(shell_origin) BETWEEN 1 AND 2048),
    presenter_session_id VARCHAR2(36 BYTE) CHECK (LENGTHB(presenter_session_id)=36),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE,
    CHECK (
        (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL)
        OR (surface_present=1 AND authority_scope IS NOT NULL AND shell_origin IS NOT NULL
            AND presenter_session_id IS NOT NULL)
    )
)
/
CREATE TRIGGER personal_steering_text_bound BEFORE INSERT OR UPDATE ON personal_steering_commands
FOR EACH ROW
DECLARE
    text_length PLS_INTEGER;
    text_bytes PLS_INTEGER := 0;
BEGIN
    text_length := DBMS_LOB.GETLENGTH(:NEW.command_text);
    IF text_length NOT BETWEEN 1 AND 16384 OR DBMS_LOB.INSTR(:NEW.command_text,CHR(0))>0 THEN
        RAISE_APPLICATION_ERROR(-20025,'Steering text exceeds its bound');
    END IF;
    FOR part_index IN 0..TRUNC((text_length-1)/2000) LOOP
        text_bytes := text_bytes + LENGTHB(DBMS_LOB.SUBSTR(:NEW.command_text,2000,1+part_index*2000));
    END LOOP;
    IF text_bytes>16384 THEN
        RAISE_APPLICATION_ERROR(-20025,'Steering text exceeds its byte bound');
    END IF;
END;
/
CREATE TABLE captured_sequential_profile_revisions (
    revision VARCHAR2(36 BYTE) PRIMARY KEY NOT NULL CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    preset_id VARCHAR2(39 BYTE) NOT NULL,
    source_event_id VARCHAR2(512 BYTE) NOT NULL UNIQUE,
    FOREIGN KEY (preset_id) REFERENCES agent_run_sequential_composition_presets(preset_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE TABLE routing_profile_candidates (
    profile_id VARCHAR2(39 BYTE) NOT NULL,
    position NUMBER(10) NOT NULL CHECK (position BETWEEN 1 AND 32),
    alias VARCHAR2(64 BYTE) NOT NULL CHECK (LENGTHB(alias) BETWEEN 1 AND 64),
    model_revision VARCHAR2(36 BYTE),
    sequential_revision VARCHAR2(36 BYTE),
    description CLOB,
    PRIMARY KEY (profile_id,position),
    UNIQUE (profile_id,alias),
    FOREIGN KEY (profile_id) REFERENCES routing_profiles(profile_id) ON DELETE CASCADE,
    FOREIGN KEY (model_revision) REFERENCES captured_model_profile_revisions(revision),
    FOREIGN KEY (sequential_revision) REFERENCES captured_sequential_profile_revisions(revision),
    CHECK ((model_revision IS NOT NULL AND sequential_revision IS NULL)
        OR (model_revision IS NULL AND sequential_revision IS NOT NULL))
)
/
CREATE TABLE routing_profile_fallbacks (
    profile_id VARCHAR2(39 BYTE) PRIMARY KEY,
    alias VARCHAR2(64 BYTE) NOT NULL,
    FOREIGN KEY (profile_id,alias) REFERENCES routing_profile_candidates(profile_id,alias) ON DELETE CASCADE
)
/
CREATE TRIGGER routing_candidate_desc_bound BEFORE INSERT OR UPDATE ON routing_profile_candidates
FOR EACH ROW
BEGIN
    IF :NEW.description IS NOT NULL AND
        (DBMS_LOB.GETLENGTH(:NEW.description)>4096 OR
         LENGTHB(DBMS_LOB.SUBSTR(:NEW.description,4096,1))>4096) THEN
        RAISE_APPLICATION_ERROR(-20025, 'Routing description exceeds its bound');
    END IF;
END;
/
-- Personal execution-command kinds and normalized ordinary conversation intent.
CREATE TABLE personal_command_kinds (
    object_id VARCHAR2(64 BYTE) PRIMARY KEY NOT NULL,
    command_kind VARCHAR2(16 BYTE) NOT NULL CHECK (command_kind IN ('ordinary_text','ordinary','function_tools','routing')),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id) ON DELETE CASCADE
)
/
-- Schedule-owned metadata is a relational projection of retained definitions.
CREATE TABLE scheduled_definition_metadata (
    object_id VARCHAR2(64 CHAR) PRIMARY KEY NOT NULL,
    title VARCHAR2(160 CHAR) NOT NULL CHECK (LENGTH(title) BETWEEN 1 AND 160 AND TRIM(title) IS NOT NULL),
    provider_id VARCHAR2(255 CHAR) NOT NULL CHECK (LENGTH(provider_id) BETWEEN 1 AND 255 AND TRIM(provider_id) IS NOT NULL),
    conversation_mode VARCHAR2(5 CHAR) NOT NULL CHECK (conversation_mode IN ('new','reuse')),
    frequency VARCHAR2(7 CHAR) NOT NULL CHECK (frequency IN ('once','hourly','daily','weekly','monthly')),
    timezone VARCHAR2(100 CHAR) NOT NULL CHECK (LENGTH(timezone) BETWEEN 1 AND 100 AND TRIM(timezone) IS NOT NULL),
    hour NUMBER NOT NULL CHECK (hour BETWEEN 0 AND 23 AND hour=TRUNC(hour)),
    minute NUMBER NOT NULL CHECK (minute BETWEEN 0 AND 59 AND minute=TRUNC(minute)),
    weekday NUMBER NOT NULL CHECK (weekday BETWEEN 0 AND 6 AND weekday=TRUNC(weekday)),
    monthday NUMBER NOT NULL CHECK (monthday BETWEEN 1 AND 31 AND monthday=TRUNC(monthday)),
    once_at VARCHAR2(20 CHAR),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK ((frequency='once' AND once_at IS NOT NULL AND LENGTH(once_at)=20 AND REGEXP_LIKE(once_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$','c'))
        OR (frequency<>'once' AND once_at IS NULL))
)
/
ALTER TABLE scheduled_task_definitions ADD CONSTRAINT scheduled_definition_metadata_fk
    FOREIGN KEY(content_object_id) REFERENCES scheduled_definition_metadata(object_id)
/
CREATE TABLE personal_ordinary_commands (
    object_id VARCHAR2(64 BYTE) PRIMARY KEY NOT NULL,
    profile_revision VARCHAR2(36 BYTE) NOT NULL,
    model_id VARCHAR2(1020 BYTE) CHECK (LENGTHB(model_id) BETWEEN 1 AND 1020 AND LENGTH(model_id) BETWEEN 1 AND 255),
    model_id_present NUMBER(10) NOT NULL CHECK (model_id_present IN (0,1)),
    attachments_present NUMBER(10) NOT NULL CHECK (attachments_present IN (0,1)),
    attachment_egress_confirmed_present NUMBER(10) NOT NULL CHECK (attachment_egress_confirmed_present IN (0,1)),
    sequential_preset_id_present NUMBER(10) NOT NULL CHECK (sequential_preset_id_present IN (0,1)),
    sequential_preset_revision_present NUMBER(10) NOT NULL CHECK (sequential_preset_revision_present IN (0,1)),
    run_defaults_present NUMBER(10) NOT NULL CHECK (run_defaults_present IN (0,1)),
    surface_present NUMBER(10) NOT NULL CHECK (surface_present IN (0,1)),
    authority_scope VARCHAR2(512 BYTE) CHECK (LENGTHB(authority_scope) BETWEEN 1 AND 512),
    shell_origin VARCHAR2(2048 BYTE) CHECK (LENGTHB(shell_origin) BETWEEN 1 AND 2048),
    presenter_session_id VARCHAR2(36 BYTE) CHECK (LENGTHB(presenter_session_id)=36),
    sequential_revision VARCHAR2(36 BYTE),
    attachment_egress_confirmed NUMBER(10) NOT NULL CHECK (attachment_egress_confirmed IN (0,1)),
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
    object_id VARCHAR2(64 BYTE) NOT NULL,
    position NUMBER(10) NOT NULL CHECK (position BETWEEN 1 AND 32),
    block_text CLOB NOT NULL,
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE
)
/
CREATE INDEX personal_ordinary_commands_profile_idx ON personal_ordinary_commands(profile_revision)
/
CREATE TRIGGER personal_command_text_bound BEFORE INSERT OR UPDATE ON personal_command_text_blocks
FOR EACH ROW
DECLARE
    encoded BLOB;
    dest_offset INTEGER := 1;
    source_offset INTEGER := 1;
    language_context INTEGER := DBMS_LOB.DEFAULT_LANG_CTX;
    conversion_warning INTEGER;
    text_bytes INTEGER;
BEGIN
    IF DBMS_LOB.GETLENGTH(:NEW.block_text) NOT BETWEEN 1 AND 16384 OR DBMS_LOB.INSTR(:NEW.block_text,CHR(0))>0 THEN
        RAISE_APPLICATION_ERROR(-20025,'Captured command content exceeds its shape or length bound');
    END IF;
    -- UTF-8 conversion handles supplementary characters without splitting a surrogate pair.
    DBMS_LOB.CREATETEMPORARY(encoded,TRUE,DBMS_LOB.CALL);
    DBMS_LOB.CONVERTTOBLOB(encoded,:NEW.block_text,DBMS_LOB.LOBMAXSIZE,
        dest_offset,source_offset,NLS_CHARSET_ID('AL32UTF8'),language_context,conversion_warning);
    text_bytes := DBMS_LOB.GETLENGTH(encoded);
    DBMS_LOB.FREETEMPORARY(encoded);
    IF conversion_warning<>DBMS_LOB.NO_WARNING OR text_bytes>16384 THEN
        RAISE_APPLICATION_ERROR(-20025,'Captured command content exceeds its UTF-8 byte bound');
    END IF;
EXCEPTION WHEN OTHERS THEN
    IF DBMS_LOB.ISTEMPORARY(encoded)=1 THEN
        DBMS_LOB.FREETEMPORARY(encoded);
    END IF;
    RAISE;
END;
/
-- Typed Agent/contextual command controls and ordered child selections.
CREATE TABLE personal_command_run_defaults (
    object_id VARCHAR2(64 BYTE) PRIMARY KEY NOT NULL,
    computer_allowance NUMBER NOT NULL CHECK (computer_allowance BETWEEN 1 AND 9007199254740991 AND computer_allowance=TRUNC(computer_allowance)),
    delegation_lifetime_seconds NUMBER NOT NULL CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991 AND delegation_lifetime_seconds=TRUNC(delegation_lifetime_seconds)),
    response_operators_present NUMBER(10) NOT NULL CHECK (response_operators_present IN (0,1)),
    FOREIGN KEY (object_id) REFERENCES personal_ordinary_commands(object_id) ON DELETE CASCADE
)
/
CREATE TABLE personal_command_response_operators (
    object_id VARCHAR2(64 BYTE) NOT NULL,
    position NUMBER(10) NOT NULL CHECK (position BETWEEN 1 AND 32),
    provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(provider_id) BETWEEN 1 AND 255),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_command_run_defaults(object_id) ON DELETE CASCADE
)
/
CREATE TABLE personal_command_attachments (
    object_id VARCHAR2(64 BYTE) NOT NULL,
    position NUMBER(2) NOT NULL CHECK (position BETWEEN 1 AND 8),
    artifact_version_id VARCHAR2(512 BYTE) NOT NULL,
    display_name VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(display_name) BETWEEN 1 AND 255),
    media_type VARCHAR2(127 BYTE) NOT NULL CHECK (LENGTHB(media_type) BETWEEN 1 AND 127),
    PRIMARY KEY (object_id,position),
    UNIQUE (object_id,artifact_version_id),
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
    binding_digest VARCHAR2(71 BYTE) PRIMARY KEY NOT NULL CHECK (REGEXP_LIKE(binding_digest,'^sha256:[0-9a-f]{64}$','c')),
    binding_id VARCHAR2(36 BYTE) NOT NULL CHECK (REGEXP_LIKE(binding_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$','c')),
    source_event_id VARCHAR2(512 BYTE) NOT NULL,
    binding_position NUMBER(10) NOT NULL CHECK (binding_position BETWEEN 1 AND 32),
    UNIQUE (source_event_id,binding_position),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE TABLE captured_routing_profile_revisions (
    revision VARCHAR2(36 BYTE) PRIMARY KEY NOT NULL CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    profile_id VARCHAR2(39 BYTE) NOT NULL,
    source_event_id VARCHAR2(512 BYTE) NOT NULL UNIQUE,
    FOREIGN KEY (profile_id) REFERENCES routing_profiles(profile_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE TABLE personal_execution_controls (
    object_id VARCHAR2(64 BYTE) NOT NULL,
    computer_allowance NUMBER NOT NULL CHECK (computer_allowance BETWEEN 1 AND 9007199254740991 AND computer_allowance=TRUNC(computer_allowance)),
    delegation_lifetime_seconds NUMBER NOT NULL CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991 AND delegation_lifetime_seconds=TRUNC(delegation_lifetime_seconds)),
    attachments_present NUMBER(10) NOT NULL CHECK (attachments_present IN (0,1)),
    attachment_egress_confirmed_present NUMBER(10) NOT NULL CHECK (attachment_egress_confirmed_present IN (0,1)),
    read_requests_present NUMBER(10) NOT NULL CHECK (read_requests_present IN (0,1)),
    response_construction_present NUMBER(10) NOT NULL CHECK (response_construction_present IN (0,1)),
    surface_present NUMBER(10) NOT NULL CHECK (surface_present IN (0,1)),
    attachment_egress_confirmed NUMBER(10) NOT NULL CHECK (attachment_egress_confirmed IN (0,1)),
    response_selection_present NUMBER(10) NOT NULL CHECK (response_selection_present IN (0,1)),
    authority_scope VARCHAR2(512 BYTE) CHECK (LENGTHB(authority_scope) BETWEEN 1 AND 512),
    shell_origin VARCHAR2(2048 BYTE) CHECK (LENGTHB(shell_origin) BETWEEN 1 AND 2048),
    presenter_session_id VARCHAR2(36 BYTE) CHECK (LENGTHB(presenter_session_id)=36),
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_command_kinds(object_id) ON DELETE CASCADE,
    CHECK (attachment_egress_confirmed=0 OR (attachments_present=1 AND attachment_egress_confirmed_present=1)),
    CHECK (response_selection_present=0 OR response_construction_present=1),
    CHECK (surface_present=1 OR (authority_scope IS NULL AND shell_origin IS NULL AND presenter_session_id IS NULL))
)
/
CREATE TABLE personal_tool_commands (
    object_id VARCHAR2(64 BYTE) NOT NULL,
    profile_revision VARCHAR2(36 BYTE) NOT NULL,
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_sequential_profile_revisions(revision)
)
/
CREATE TABLE personal_router_commands (
    object_id VARCHAR2(64 BYTE) NOT NULL,
    profile_revision VARCHAR2(36 BYTE) NOT NULL,
    PRIMARY KEY (object_id),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE,
    FOREIGN KEY (profile_revision) REFERENCES captured_routing_profile_revisions(revision)
)
/
CREATE TABLE personal_execution_read_requests (
    object_id VARCHAR2(64 BYTE) NOT NULL,
    position NUMBER(10) NOT NULL CHECK (position BETWEEN 1 AND 32),
    maximum_call_count NUMBER(10) NOT NULL CHECK (maximum_call_count BETWEEN 1 AND 32),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE
)
/
CREATE TABLE personal_execution_read_bindings (
    object_id VARCHAR2(64 BYTE) NOT NULL,
    request_position NUMBER(10) NOT NULL CHECK (request_position BETWEEN 1 AND 32),
    binding_digest VARCHAR2(71 BYTE) NOT NULL,
    PRIMARY KEY (object_id,request_position,binding_digest),
    FOREIGN KEY (object_id,request_position) REFERENCES personal_execution_read_requests(object_id,position) ON DELETE CASCADE,
    FOREIGN KEY (binding_digest) REFERENCES captured_tool_binding_references(binding_digest)
)
/
CREATE TABLE personal_execution_read_arguments (
    object_id VARCHAR2(64 BYTE) NOT NULL,
    request_position NUMBER(10) NOT NULL CHECK (request_position BETWEEN 1 AND 32),
    position NUMBER(10) NOT NULL CHECK (position BETWEEN 1 AND 32),
    arguments_json CLOB NOT NULL CHECK (arguments_json IS JSON STRICT),
    PRIMARY KEY (object_id,request_position,position),
    FOREIGN KEY (object_id,request_position) REFERENCES personal_execution_read_requests(object_id,position) ON DELETE CASCADE
)
/
CREATE TABLE personal_execution_response_operators (
    object_id VARCHAR2(64 BYTE) NOT NULL,
    position NUMBER(10) NOT NULL CHECK (position BETWEEN 1 AND 32),
    provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(provider_id) BETWEEN 1 AND 255),
    PRIMARY KEY (object_id,position),
    FOREIGN KEY (object_id) REFERENCES personal_execution_controls(object_id) ON DELETE CASCADE
)
/
CREATE INDEX personal_tool_profile_idx ON personal_tool_commands(profile_revision)
/
CREATE INDEX personal_tool_read_binding_idx ON personal_execution_read_bindings(binding_digest)
/
CREATE TRIGGER personal_execution_arguments_bound BEFORE INSERT OR UPDATE ON personal_execution_read_arguments
FOR EACH ROW
DECLARE
    encoded BLOB;
    dest_offset INTEGER := 1;
    source_offset INTEGER := 1;
    language_context INTEGER := DBMS_LOB.DEFAULT_LANG_CTX;
    conversion_warning INTEGER;
    text_bytes INTEGER;
BEGIN
    IF DBMS_LOB.GETLENGTH(:NEW.arguments_json) NOT BETWEEN 2 AND 131072 OR DBMS_LOB.SUBSTR(:NEW.arguments_json,1,1)<>'{' THEN
        RAISE_APPLICATION_ERROR(-20026,'Captured command content exceeds its shape or length bound');
    END IF;
    -- UTF-8 conversion handles supplementary characters without splitting a surrogate pair.
    DBMS_LOB.CREATETEMPORARY(encoded,TRUE,DBMS_LOB.CALL);
    DBMS_LOB.CONVERTTOBLOB(encoded,:NEW.arguments_json,DBMS_LOB.LOBMAXSIZE,
        dest_offset,source_offset,NLS_CHARSET_ID('AL32UTF8'),language_context,conversion_warning);
    text_bytes := DBMS_LOB.GETLENGTH(encoded);
    DBMS_LOB.FREETEMPORARY(encoded);
    IF conversion_warning<>DBMS_LOB.NO_WARNING OR text_bytes>131072 THEN
        RAISE_APPLICATION_ERROR(-20026,'Captured command content exceeds its UTF-8 byte bound');
    END IF;
EXCEPTION WHEN OTHERS THEN
    IF DBMS_LOB.ISTEMPORARY(encoded)=1 THEN
        DBMS_LOB.FREETEMPORARY(encoded);
    END IF;
    RAISE;
END;
/
CREATE INDEX personal_router_profile_idx ON personal_router_commands(profile_revision)
/
CREATE INDEX captured_router_profile_idx ON captured_routing_profile_revisions(profile_id)
/
CREATE TRIGGER ORACLE_CHANGED_64BF248A3281 BEFORE INSERT OR UPDATE OR DELETE ON CAPTURED_ARTIFACT_VERSIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_39231E3844CA BEFORE INSERT OR UPDATE OR DELETE ON CAPTURED_FILE_OBJECTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_5C2693F1256C BEFORE INSERT OR UPDATE OR DELETE ON CAPTURED_MODEL_PROFILE_REVISIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_1D5C76C1B751 BEFORE INSERT OR UPDATE OR DELETE ON CAPTURED_ROUTING_PROFILE_REVISIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_0DE7005CC35F BEFORE INSERT OR UPDATE OR DELETE ON CAPTURED_SEQUENTIAL_PROFILE_REVISIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_B643FBA9C7B0 BEFORE INSERT OR UPDATE OR DELETE ON CAPTURED_TOOL_BINDING_REFERENCES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_3B161FDF1B79 BEFORE INSERT OR UPDATE OR DELETE ON MANAGED_INPUT_ATTACHMENTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_EF767CF6A583 BEFORE INSERT OR UPDATE OR DELETE ON MANAGED_INPUT_COMMANDS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_5E7C8F2A4964 BEFORE INSERT OR UPDATE OR DELETE ON MANAGED_INPUT_TEXT_BLOCKS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_56EAE6FA8D9E BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_COMMAND_ATTACHMENTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_C18518EE119B BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_COMMAND_KINDS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_9F903C568E1E BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_COMMAND_RESPONSE_OPERATORS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_970D44F9A3B1 BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_COMMAND_RUN_DEFAULTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_2289D0A7295C BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_COMMAND_TEXT_BLOCKS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_8DCA384639C8 BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_EXECUTION_CONTROLS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_88AB62A51E4B BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_EXECUTION_READ_ARGUMENTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_1059BFD5A93E BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_EXECUTION_READ_BINDINGS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_4DD55FEA289B BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_EXECUTION_READ_REQUESTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_03AD67009712 BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_EXECUTION_RESPONSE_OPERATORS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_757E9C837D0A BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_ORDINARY_COMMANDS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_0C600212B785 BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_ROUTER_COMMANDS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_6F8F86A66AD2 BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_STEERING_COMMANDS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_2CFEC19F12EA BEFORE INSERT OR UPDATE OR DELETE ON PERSONAL_TOOL_COMMANDS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_42A568AE31C9 BEFORE INSERT OR UPDATE OR DELETE ON ROUTING_PROFILE_CANDIDATES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_E586422B775E BEFORE INSERT OR UPDATE OR DELETE ON ROUTING_PROFILE_FALLBACKS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_F48F578977A2 BEFORE INSERT OR UPDATE OR DELETE ON SCHEDULED_DEFINITION_METADATA BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_361A474FB1FD BEFORE INSERT OR UPDATE OR DELETE ON STRUCTURED_CONTENT_OBJECTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_7A628E535A90 BEFORE INSERT OR UPDATE OR DELETE ON STRUCTURED_CONTENT_REFERENCES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
