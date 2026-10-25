-- Conversation metadata, durable turn projections and sealed attachment selectors.
-- Complete startup admission and execution authority remain with their own owners.
CREATE TABLE conversation_agent_sessions (
    conversation_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES branes(id),
    title_override VARCHAR2(160 BYTE),
    archived NUMBER(1) DEFAULT 0 NOT NULL CHECK (archived IN (0,1)),
    revision NUMBER(19) NOT NULL CHECK (revision > 0),
    latest_event_id VARCHAR2(36 CHAR) NOT NULL REFERENCES events(id),
    latest_event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    created_at VARCHAR2(24 BYTE) NOT NULL,
    updated_at VARCHAR2(24 BYTE) NOT NULL
)
/
CREATE TABLE conversation_agent_turns (
    turn_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES branes(id),
    conversation_id VARCHAR2(36 CHAR) NOT NULL REFERENCES branes(id),
    submitted_message_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    submitted_content_object_id VARCHAR2(64 BYTE) NOT NULL,
    preset_id VARCHAR2(39 BYTE) NOT NULL,
    preset_revision VARCHAR2(36 BYTE) NOT NULL,
    preset_display_name VARCHAR2(128 BYTE) NOT NULL,
    agent_provider_id VARCHAR2(255 BYTE) NOT NULL,
    agent_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL,
    conversation_authority_agent_provider_id VARCHAR2(255 BYTE) NOT NULL,
    conversation_authority_agent_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL,
    web_presenter_session_id VARCHAR2(36 CHAR),
    model_provider_id VARCHAR2(255 BYTE) NOT NULL,
    model_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL,
    model_id VARCHAR2(255 BYTE) NOT NULL,
    execution_profile VARCHAR2(255 BYTE) NOT NULL,
    state VARCHAR2(24 BYTE) NOT NULL CHECK (state IN (
        'queued','running','cancellation_requested','cancelled','completed','failed','outcome_unknown')),
    revision NUMBER(19) NOT NULL CHECK (revision > 0),
    command_origin VARCHAR2(16 BYTE) NOT NULL CHECK (command_origin IN (
        'local.cli','local.http','remote.channel','managed.http')),
    claimed_generation_id VARCHAR2(36 CHAR),
    agent_run_invocation_id VARCHAR2(36 CHAR),
    job_id VARCHAR2(36 BYTE) REFERENCES jobs(id),
    run_id VARCHAR2(36 BYTE) REFERENCES runs(id),
    move_id VARCHAR2(36 BYTE) REFERENCES moves(id),
    output_message_id VARCHAR2(36 CHAR) UNIQUE REFERENCES branes(id),
    output_content_object_id VARCHAR2(64 BYTE),
    accepted_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    accepted_event_sequence NUMBER(19) NOT NULL UNIQUE REFERENCES events(sequence),
    latest_event_id VARCHAR2(36 CHAR) NOT NULL REFERENCES events(id),
    latest_event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    reason_code VARCHAR2(64 BYTE) NOT NULL,
    reason VARCHAR2(256 BYTE) NOT NULL,
    created_at VARCHAR2(24 BYTE) NOT NULL,
    updated_at VARCHAR2(24 BYTE) NOT NULL,
    started_at VARCHAR2(24 BYTE),
    terminal_at VARCHAR2(24 BYTE),
    history_id VARCHAR2(36 CHAR) NOT NULL,
    CHECK (latest_event_sequence >= accepted_event_sequence),
    CHECK (updated_at >= created_at AND (started_at IS NULL OR started_at >= created_at)
        AND (terminal_at IS NULL OR terminal_at >= COALESCE(started_at,created_at)))
)
/
CREATE INDEX conversation_turn_order_idx ON conversation_agent_turns(conversation_id,accepted_event_sequence)
/
CREATE INDEX conversation_turn_state_idx ON conversation_agent_turns(conversation_id,state,accepted_event_sequence)
/
CREATE UNIQUE INDEX conversation_turn_one_active_idx ON conversation_agent_turns (
    CASE WHEN state IN ('queued','running','cancellation_requested') THEN conversation_id END,
    CASE WHEN state IN ('queued','running','cancellation_requested') THEN history_id END
)
/
CREATE INDEX conversation_turn_cohort_sequence
    ON conversation_agent_turns(conversation_id,history_id,accepted_event_sequence)
/
ALTER TABLE conversation_agent_turns ADD CHECK (
    (state='queued' AND claimed_generation_id IS NULL AND agent_run_invocation_id IS NULL
        AND job_id IS NULL AND run_id IS NULL AND move_id IS NULL AND output_message_id IS NULL
        AND output_content_object_id IS NULL AND started_at IS NULL AND terminal_at IS NULL)
    OR (state IN ('running','cancellation_requested') AND claimed_generation_id IS NOT NULL
        AND output_message_id IS NULL AND output_content_object_id IS NULL
        AND started_at IS NOT NULL AND terminal_at IS NULL)
    OR (state='completed' AND claimed_generation_id IS NOT NULL AND agent_run_invocation_id IS NOT NULL
        AND job_id IS NOT NULL AND run_id IS NOT NULL AND move_id IS NOT NULL
        AND output_message_id IS NOT NULL AND output_content_object_id IS NOT NULL
        AND started_at IS NOT NULL AND terminal_at IS NOT NULL)
    OR (state IN ('failed','outcome_unknown') AND claimed_generation_id IS NOT NULL
        AND output_message_id IS NULL AND output_content_object_id IS NULL
        AND started_at IS NOT NULL AND terminal_at IS NOT NULL)
    OR (state='cancelled' AND output_message_id IS NULL AND output_content_object_id IS NULL
        AND terminal_at IS NOT NULL AND ((claimed_generation_id IS NULL AND started_at IS NULL)
            OR (claimed_generation_id IS NOT NULL AND started_at IS NOT NULL)))
)
/
CREATE OR REPLACE TRIGGER turn_history_cohort_guard
BEFORE INSERT OR UPDATE ON conversation_agent_turns
FOR EACH ROW
DECLARE
    matches NUMBER;
BEGIN
    IF UPDATING AND :NEW.history_id <> :OLD.history_id THEN
        RAISE_APPLICATION_ERROR(-20011, 'Turn history is immutable');
    END IF;
    SELECT COUNT(*) INTO matches FROM events e
    WHERE e.id=:NEW.accepted_event_id AND e.sequence=:NEW.accepted_event_sequence
        AND e.event_type='kernel.conversation.turn.accepted' AND e.source='kernel.conversation.runtime'
        AND JSON_EXISTS(e.payload_json, '$?(@.turn_id.type() == "string" && @.conversation_id.type() == "string")')
        AND JSON_VALUE(e.payload_json, '$.turn_id' RETURNING VARCHAR2(36) NULL ON ERROR)=:NEW.turn_id
        AND JSON_VALUE(e.payload_json, '$.conversation_id' RETURNING VARCHAR2(36) NULL ON ERROR)=:NEW.conversation_id
        AND CASE WHEN JSON_EXISTS(e.payload_json, '$.managed')
            THEN JSON_VALUE(e.payload_json, '$.managed.history_id' RETURNING VARCHAR2(36) NULL ON ERROR)
            ELSE (SELECT history_id FROM core_storage_identity WHERE singleton=1) END = :NEW.history_id;
    IF matches <> 1 THEN
        RAISE_APPLICATION_ERROR(-20012, 'Turn history requires canonical acceptance');
    END IF;
END;
/
CREATE TABLE conversation_agent_turn_attachments (
    turn_id VARCHAR2(36 BYTE) NOT NULL REFERENCES conversation_agent_turns(turn_id) ON DELETE CASCADE,
    position NUMBER(2) NOT NULL CHECK (position BETWEEN 1 AND 8),
    relation_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES relations(id),
    artifact_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    artifact_version_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    content_object_id VARCHAR2(64 BYTE) NOT NULL CHECK (REGEXP_LIKE(content_object_id, '^[0-9a-f]{64}$', 'c')),
    display_name VARCHAR2(255 BYTE) NOT NULL,
    media_type VARCHAR2(127 BYTE) NOT NULL,
    size_bytes NUMBER(10) NOT NULL CHECK (size_bytes BETWEEN 0 AND 16777216),
    egress_confirmed NUMBER(1) NOT NULL CHECK (egress_confirmed=1),
    PRIMARY KEY (turn_id,position),
    CONSTRAINT conversation_turn_version_uk UNIQUE (turn_id,artifact_version_id)
)
/
CREATE INDEX conversation_turn_attachment_version_idx
    ON conversation_agent_turn_attachments(artifact_version_id,turn_id)
/
-- Saved model-only Agent and embedding target profiles. No execution authority.
CREATE TABLE agent_run_model_only_composition_presets (
    preset_id VARCHAR2(39 BYTE) PRIMARY KEY CHECK (REGEXP_LIKE(preset_id, '^preset_[0-9a-f]{32}$', 'c')),
    display_name VARCHAR2(128 BYTE) NOT NULL CHECK (display_name=TRIM(display_name)),
    agent_provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (agent_provider_id=TRIM(agent_provider_id)),
    agent_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL CHECK (agent_provider_plugin_id=TRIM(agent_provider_plugin_id)),
    model_provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (model_provider_id=TRIM(model_provider_id)),
    model_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL CHECK (model_provider_plugin_id=TRIM(model_provider_plugin_id)),
    model_id VARCHAR2(255 BYTE) NOT NULL CHECK (model_id=TRIM(model_id)),
    revision VARCHAR2(36 BYTE) NOT NULL UNIQUE CHECK (REGEXP_LIKE(revision, '^rev_[0-9a-f]{32}$', 'c')),
    status VARCHAR2(7 BYTE) NOT NULL CHECK (status IN ('active','deleted')),
    created_at VARCHAR2(24 BYTE) NOT NULL,
    updated_at VARCHAR2(24 BYTE) NOT NULL,
    deleted_at VARCHAR2(24 BYTE),
    CHECK (updated_at >= created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR
        (status='deleted' AND deleted_at IS NOT NULL AND deleted_at>=created_at))
)
/
CREATE INDEX model_only_presets_status_updated_idx
    ON agent_run_model_only_composition_presets(status,updated_at,preset_id)
/
CREATE TABLE agent_run_model_only_composition_preset_default (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    preset_id VARCHAR2(39 BYTE) NOT NULL REFERENCES agent_run_model_only_composition_presets(preset_id),
    preset_revision VARCHAR2(36 BYTE) NOT NULL CHECK (REGEXP_LIKE(preset_revision, '^rev_[0-9a-f]{32}$', 'c')),
    set_at VARCHAR2(24 BYTE) NOT NULL
)
/
CREATE TABLE model_embedding_target_presets (
    preset_id VARCHAR2(45 BYTE) PRIMARY KEY CHECK (REGEXP_LIKE(preset_id, '^embed_preset_[0-9a-f]{32}$', 'c')),
    display_name VARCHAR2(128 BYTE) NOT NULL CHECK (display_name=TRIM(display_name)),
    embedding_provider_id VARCHAR2(255 BYTE) NOT NULL,
    embedding_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL,
    embedding_model_id VARCHAR2(255 BYTE) NOT NULL,
    revision VARCHAR2(36 BYTE) NOT NULL UNIQUE CHECK (REGEXP_LIKE(revision, '^rev_[0-9a-f]{32}$', 'c')),
    status VARCHAR2(7 BYTE) NOT NULL CHECK (status IN ('active','deleted')),
    created_at VARCHAR2(24 BYTE) NOT NULL,
    updated_at VARCHAR2(24 BYTE) NOT NULL,
    deleted_at VARCHAR2(24 BYTE),
    CHECK (updated_at >= created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR
        (status='deleted' AND deleted_at IS NOT NULL AND deleted_at>=created_at))
)
/
CREATE INDEX embedding_presets_status_updated
    ON model_embedding_target_presets(status,updated_at,preset_id)
/
CREATE TABLE model_embedding_target_preset_default (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    preset_id VARCHAR2(45 BYTE) NOT NULL REFERENCES model_embedding_target_presets(preset_id),
    preset_revision VARCHAR2(36 BYTE) NOT NULL CHECK (REGEXP_LIKE(preset_revision, '^rev_[0-9a-f]{32}$', 'c')),
    set_at VARCHAR2(24 BYTE) NOT NULL
)
/
-- Sequential and function-tool Agent profiles with revision-bound children.
CREATE TABLE agent_run_sequential_composition_presets (
    preset_id VARCHAR2(39 BYTE) PRIMARY KEY CHECK (REGEXP_LIKE(preset_id, '^preset_[0-9a-f]{32}$', 'c')),
    family VARCHAR2(80 BYTE) NOT NULL CHECK (family IN (
        'agent.run.composition_preset.sequential_trusted_host.v1',
        'agent.run.composition_preset.sequential_trusted_host.v2',
        'agent.run.composition_preset.sequential_trusted_host.v3',
        'agent.run.composition_preset.sequential_trusted_host.v4',
        'agent.run.composition_preset.sequential_trusted_host.v5',
        'agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
    )),
    display_name VARCHAR2(128 BYTE) NOT NULL CHECK (LENGTHB(display_name) BETWEEN 1 AND 128 AND display_name=TRIM(display_name)),
    agent_provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(agent_provider_id) BETWEEN 1 AND 255),
    agent_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(agent_provider_plugin_id) BETWEEN 1 AND 255),
    model_provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(model_provider_id) BETWEEN 1 AND 255),
    model_provider_plugin_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(model_provider_plugin_id) BETWEEN 1 AND 255),
    model_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(model_id) BETWEEN 1 AND 255),
    memory_mode VARCHAR2(8 BYTE) NOT NULL CHECK (memory_mode IN ('disabled','bound')),
    memory_plugin_id VARCHAR2(255 BYTE), memory_recall_provider_id VARCHAR2(255 BYTE), memory_observe_provider_id VARCHAR2(255 BYTE), memory_scope_id VARCHAR2(255 BYTE),
    computer_resource_reference VARCHAR2(36 BYTE), computer_selection_id VARCHAR2(71 BYTE),
    image_generation_provider_id VARCHAR2(255 BYTE), image_generation_provider_plugin_id VARCHAR2(255 BYTE), image_generation_model_id VARCHAR2(255 BYTE),
    web_search_provider_id VARCHAR2(255 BYTE), web_search_provider_plugin_id VARCHAR2(255 BYTE), web_search_model_id VARCHAR2(255 BYTE),
    function_tool_binding_set_digest VARCHAR2(71 BYTE) CHECK (REGEXP_LIKE(function_tool_binding_set_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    function_tool_execution_profile VARCHAR2(100 BYTE),
    CHECK (function_tool_execution_profile IS NULL OR (
        family='agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
        AND function_tool_execution_profile IN (
            'agent.run.sequential.conversation_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4'
        )
    )),
    revision VARCHAR2(36 BYTE) NOT NULL UNIQUE CHECK (REGEXP_LIKE(revision, '^rev_[0-9a-f]{32}$', 'c')),
    status VARCHAR2(7 BYTE) NOT NULL CHECK (status IN ('active','deleted')),
    created_at VARCHAR2(24 BYTE) NOT NULL, updated_at VARCHAR2(24 BYTE) NOT NULL, deleted_at VARCHAR2(24 BYTE),
    UNIQUE(preset_id,revision,family),
    CHECK (updated_at>=created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR (status='deleted' AND deleted_at IS NOT NULL AND deleted_at>=created_at)),
    CHECK ((memory_mode='disabled' AND memory_plugin_id IS NULL AND memory_recall_provider_id IS NULL AND memory_observe_provider_id IS NULL AND memory_scope_id IS NULL)
        OR (memory_mode='bound' AND memory_plugin_id IS NOT NULL AND memory_recall_provider_id IS NOT NULL AND memory_observe_provider_id IS NOT NULL AND memory_scope_id IS NOT NULL)),
    CHECK ((family IN ('agent.run.composition_preset.sequential_trusted_host.v5','agent.run.composition_preset.sequential_function_tools_trusted_host.v1') AND computer_resource_reference IS NULL AND computer_selection_id IS NOT NULL AND REGEXP_LIKE(computer_selection_id, '^sha256:[0-9a-f]{64}$', 'c'))
        OR (family NOT IN ('agent.run.composition_preset.sequential_trusted_host.v5','agent.run.composition_preset.sequential_function_tools_trusted_host.v1') AND computer_resource_reference IS NOT NULL AND computer_selection_id IS NULL)),
    CHECK ((image_generation_provider_id IS NULL AND image_generation_provider_plugin_id IS NULL AND image_generation_model_id IS NULL)
        OR (image_generation_provider_id IS NOT NULL AND image_generation_provider_plugin_id IS NOT NULL AND image_generation_model_id IS NOT NULL)),
    CHECK ((web_search_provider_id IS NULL AND web_search_provider_plugin_id IS NULL AND web_search_model_id IS NULL)
        OR (web_search_provider_id IS NOT NULL AND web_search_provider_plugin_id IS NOT NULL AND web_search_model_id IS NOT NULL)),
    CHECK (family!='agent.run.composition_preset.sequential_trusted_host.v1' OR (image_generation_provider_id IS NULL AND web_search_provider_id IS NULL)),
    CHECK ((family='agent.run.composition_preset.sequential_function_tools_trusted_host.v1' AND function_tool_binding_set_digest IS NOT NULL)
        OR (family!='agent.run.composition_preset.sequential_function_tools_trusted_host.v1' AND function_tool_binding_set_digest IS NULL AND function_tool_execution_profile IS NULL))
)
/
CREATE INDEX sequential_presets_status_updated ON agent_run_sequential_composition_presets(status,updated_at,preset_id)
/
CREATE TABLE agent_run_sequential_composition_preset_default (
    singleton NUMBER(3) PRIMARY KEY CHECK (singleton=1),
    preset_id VARCHAR2(39 BYTE) NOT NULL REFERENCES agent_run_sequential_composition_presets(preset_id),
    preset_revision VARCHAR2(36 BYTE) NOT NULL CHECK (REGEXP_LIKE(preset_revision, '^rev_[0-9a-f]{32}$', 'c')),
    set_at VARCHAR2(24 BYTE) NOT NULL
)
/
CREATE TABLE agent_run_function_tool_preset_bindings (
    preset_id VARCHAR2(39 BYTE) NOT NULL, preset_revision VARCHAR2(36 BYTE) NOT NULL,
    preset_family VARCHAR2(80 BYTE) NOT NULL CHECK (preset_family='agent.run.composition_preset.sequential_function_tools_trusted_host.v1'),
    ordinal NUMBER(3) NOT NULL CHECK (ordinal BETWEEN 1 AND 32),
    binding_id VARCHAR2(36 BYTE) NOT NULL CHECK (length(binding_id)=36),
    source_class VARCHAR2(16 BYTE) NOT NULL CHECK (source_class IN ('typed_capability','remote_mcp')),
    binding_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(binding_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    binding_json CLOB NOT NULL CHECK (binding_json IS JSON STRICT),
    PRIMARY KEY(preset_id,preset_revision,ordinal), UNIQUE(preset_id,preset_revision,binding_id),
    FOREIGN KEY(preset_id,preset_revision,preset_family) REFERENCES agent_run_sequential_composition_presets(preset_id,revision,family) ON DELETE CASCADE
)
/
CREATE TABLE routing_profiles (
    profile_id VARCHAR2(39 BYTE) PRIMARY KEY,
    revision VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    status VARCHAR2(7 BYTE) NOT NULL CHECK (status IN ('active','deleted')),
    created_at VARCHAR2(24 BYTE) NOT NULL,
    updated_at VARCHAR2(24 BYTE) NOT NULL,
    deleted_at VARCHAR2(24 BYTE),
    display_name VARCHAR2(128 BYTE) NOT NULL CHECK (LENGTHB(display_name) BETWEEN 1 AND 128),
    router_provider_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(router_provider_id) BETWEEN 1 AND 255),
    router_plugin_id VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(router_plugin_id) BETWEEN 1 AND 255),
    router_manifest_digest VARCHAR2(71 BYTE) NOT NULL CHECK (LENGTHB(router_manifest_digest) BETWEEN 1 AND 71),
    router_runtime_artifact_revision VARCHAR2(255 BYTE) NOT NULL CHECK (LENGTHB(router_runtime_artifact_revision) BETWEEN 1 AND 255),
    router_settings_revision VARCHAR2(255 BYTE) CHECK (LENGTHB(router_settings_revision) BETWEEN 1 AND 255),
    source_event_id VARCHAR2(512 BYTE) NOT NULL UNIQUE,
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (updated_at>=created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR (status='deleted' AND deleted_at IS NOT NULL AND deleted_at=updated_at))
)
/
-- Event-derived local selection and remote executor custody. No raw credentials.
CREATE TABLE local_managed_contexts (
    context_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    ownership_relation_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES relations(id),
    local_principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    configuration_digest VARCHAR2(64 BYTE) NOT NULL CHECK (LENGTH(configuration_digest)=64),
    configuration_json CLOB NOT NULL CHECK (configuration_json IS JSON STRICT),
    remote_principal_id VARCHAR2(36 BYTE) NOT NULL,
    remote_private_space_id VARCHAR2(36 BYTE) NOT NULL,
    state VARCHAR2(6 BYTE) NOT NULL CHECK (state IN ('active','left')),
    revision NUMBER(19) NOT NULL CHECK (revision>=1),
    joined_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    source_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    UNIQUE (local_principal_id,configuration_digest,remote_principal_id,remote_private_space_id)
)
/
CREATE TABLE local_node_bindings (
    binding_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    context_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES local_managed_contexts(context_id),
    local_principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    credential_id VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    revision NUMBER(19) NOT NULL CHECK (revision>=1),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT),
    prepared_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    source_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id)
)
/
CREATE TABLE enrolled_nodes (
    node_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    ownership_relation_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES relations(id),
    store_id VARCHAR2(36 BYTE) NOT NULL,
    history_id VARCHAR2(36 BYTE) NOT NULL,
    context_id VARCHAR2(255 CHAR) NOT NULL,
    principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    private_space_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    credential_id VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    verifier_digest VARCHAR2(64 BYTE) NOT NULL CHECK (LENGTH(verifier_digest)=64),
    state VARCHAR2(7 BYTE) NOT NULL CHECK (state IN ('active','revoked')),
    revision NUMBER(19) NOT NULL CHECK (revision>=1),
    enrollment_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    source_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    FOREIGN KEY (context_id,principal_id) REFERENCES managed_memberships(context_id,principal_id)
)
/
CREATE TABLE enrolled_node_credentials (
    credential_id VARCHAR2(36 BYTE) PRIMARY KEY,
    verifier_digest VARCHAR2(64 BYTE) NOT NULL UNIQUE CHECK (LENGTH(verifier_digest)=64),
    node_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    purpose VARCHAR2(22 BYTE) NOT NULL CHECK (purpose IN ('new_work','prior_attempt_evidence')),
    source_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id)
)
/
CREATE TABLE prior_attempt_authorities (
    authority_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    node_relation_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES relations(id),
    node_id VARCHAR2(36 BYTE) NOT NULL REFERENCES enrolled_nodes(node_id),
    store_id VARCHAR2(36 BYTE) NOT NULL,
    history_id VARCHAR2(36 BYTE) NOT NULL,
    context_id VARCHAR2(255 CHAR) NOT NULL,
    principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    private_space_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    operation_id VARCHAR2(36 BYTE) NOT NULL,
    attempt_id VARCHAR2(36 BYTE) NOT NULL,
    origin_generation VARCHAR2(36 BYTE) NOT NULL,
    evidence_contract VARCHAR2(255 CHAR) NOT NULL,
    credential_id VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    verifier_digest VARCHAR2(64 BYTE) NOT NULL CHECK (LENGTH(verifier_digest)=64),
    intake_state VARCHAR2(7 BYTE) NOT NULL CHECK (intake_state IN ('active','revoked')),
    custody_state VARCHAR2(10 BYTE) NOT NULL CHECK (custody_state IN ('unresolved','settled','disposed')),
    revision NUMBER(19) NOT NULL CHECK (revision>=1),
    retained_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    source_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    UNIQUE (store_id,history_id,node_id,operation_id,attempt_id)
)
/
-- Origin-local uncertain work and private managed queue projections.
CREATE TABLE origin_attempt_custody (
    custody_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    context_id VARCHAR2(36 BYTE) NOT NULL REFERENCES local_managed_contexts(context_id),
    local_principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    store_id VARCHAR2(36 BYTE) NOT NULL,
    history_id VARCHAR2(36 BYTE) NOT NULL,
    node_id VARCHAR2(36 BYTE) NOT NULL,
    operation_id VARCHAR2(36 BYTE) NOT NULL,
    attempt_id VARCHAR2(36 BYTE) NOT NULL,
    custody_state VARCHAR2(10 BYTE) NOT NULL CHECK (custody_state IN ('unresolved','settled','disposed')),
    revision NUMBER(19) NOT NULL CHECK (revision>=1),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT),
    prepared_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    source_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    UNIQUE (store_id,history_id,node_id,operation_id,attempt_id)
)
/
CREATE TABLE conversation_pending_inputs (
    input_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    session_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    "MODE" VARCHAR2(5 BYTE) NOT NULL CHECK ("MODE" IN ('queue','steer')),
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    state VARCHAR2(11 BYTE) NOT NULL CHECK (state IN ('pending','dispatching','running','applied','held','completed','removed')),
    position NUMBER(19) NOT NULL CHECK (position>0),
    command_object_id VARCHAR2(64 BYTE) NOT NULL,
    request_digest VARCHAR2(64 BYTE) NOT NULL,
    target_turn_id VARCHAR2(36 BYTE) REFERENCES branes(id),
    turn_id VARCHAR2(36 BYTE) REFERENCES branes(id),
    reason CLOB,
    latest_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id)
)
/
CREATE INDEX pending_input_session_idx ON conversation_pending_inputs(session_id)
/
CREATE TABLE managed_pending_input_origins (
    input_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES conversation_pending_inputs(input_id) ON DELETE CASCADE,
    session_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    store_id VARCHAR2(36 BYTE) NOT NULL,
    history_id VARCHAR2(36 BYTE) NOT NULL,
    context_id VARCHAR2(255 CHAR) NOT NULL,
    principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    private_space_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    node_id VARCHAR2(36 BYTE) NOT NULL REFERENCES enrolled_nodes(node_id),
    enrollment_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    source_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id)
)
/
CREATE INDEX managed_origin_session_idx ON managed_pending_input_origins(session_id)
/
CREATE TABLE conversation_input_controls (
    session_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    history_id VARCHAR2(36 BYTE) NOT NULL,
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    paused NUMBER(1) NOT NULL CHECK (paused IN (0,1)),
    reviewed_turn_id VARCHAR2(36 BYTE) REFERENCES branes(id),
    latest_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    PRIMARY KEY (history_id,session_id)
)
/
CREATE TRIGGER input_control_history_guard BEFORE INSERT OR UPDATE ON conversation_input_controls
FOR EACH ROW
DECLARE
    matching_facts NUMBER;
BEGIN
    IF UPDATING AND :NEW.history_id<>:OLD.history_id THEN
        RAISE_APPLICATION_ERROR(-20013,'Queue control history is immutable');
    END IF;
    SELECT COUNT(*) INTO matching_facts FROM events e WHERE e.id=:NEW.latest_event_id
        AND e.event_type='kernel.conversation_inputs.control.updated'
        AND e.source='kernel.conversation_inputs'
        AND JSON_EXISTS(e.payload_json,
            '$?(@.session_id.type() == "string" && @.history_id.type() == "string" && @.session_id == $session_id && @.history_id == $history_id)'
            PASSING :NEW.session_id AS "session_id", :NEW.history_id AS "history_id");
    IF matching_facts<>1 THEN
        RAISE_APPLICATION_ERROR(-20014,'Queue control history requires its canonical event');
    END IF;
END;
/
-- Independent routing and scheduled submission owners share the caller's writer.
CREATE TABLE conversation_routing_attempts (
    attempt_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    conversation_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    request_key_digest VARCHAR2(71 BYTE) NOT NULL UNIQUE,
    state VARCHAR2(32 BYTE) NOT NULL,
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    turn_id VARCHAR2(36 BYTE) UNIQUE REFERENCES branes(id),
    latest_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT)
)
/
CREATE UNIQUE INDEX routing_active_conversation ON conversation_routing_attempts (
    CASE WHEN state IN ('reserved','classifying','selected','dispatching') THEN conversation_id END
)
/
CREATE TABLE scheduled_task_definitions (
    definition_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES events(id),
    schedule_id VARCHAR2(36 BYTE) NOT NULL,
    content_object_id VARCHAR2(64 BYTE) NOT NULL,
    UNIQUE(schedule_id, definition_id)
)
/
CREATE TABLE scheduled_occurrences (
    occurrence_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    definition_id VARCHAR2(36 BYTE) NOT NULL REFERENCES scheduled_task_definitions(definition_id),
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    due_at VARCHAR2(64 BYTE) NOT NULL,
    state VARCHAR2(15 BYTE) NOT NULL CHECK (state IN ('claimed','running','completed','failed','cancelled','outcome_unknown','skipped')),
    session_id VARCHAR2(36 BYTE),
    turn_id VARCHAR2(36 BYTE),
    reason CLOB,
    latest_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    UNIQUE (definition_id,due_at),
    CHECK(turn_id IS NULL OR session_id IS NOT NULL)
)
/
CREATE TABLE scheduled_tasks (
    schedule_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    definition_id VARCHAR2(36 BYTE) NOT NULL,
    state VARCHAR2(9 BYTE) NOT NULL CHECK (state IN ('active','paused','completed','missed','deleted')),
    next_at VARCHAR2(64 BYTE),
    conversation_id VARCHAR2(36 BYTE),
    reason CLOB,
    latest_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    FOREIGN KEY(schedule_id, definition_id)
        REFERENCES scheduled_task_definitions(schedule_id, definition_id),
    CHECK (state<>'active' OR next_at IS NOT NULL)
)
/
CREATE INDEX scheduled_occurrence_session ON scheduled_occurrences(session_id)
/
CREATE INDEX scheduled_current_time ON scheduled_tasks(next_at,schedule_id)
/
CREATE INDEX scheduled_occurrence_turn ON scheduled_occurrences(turn_id)
/
-- Content-free ownership/deletion receipts survive removal of their graph.
CREATE TABLE private_conversation_deletions (
    conversation_id VARCHAR2(36 BYTE) PRIMARY KEY,
    principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    private_space_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    conversation_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    ownership_relation_id VARCHAR2(36 BYTE) NOT NULL,
    ownership_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    deletion_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    previous_revision NUMBER(19) NOT NULL CHECK (previous_revision>0),
    command_origin VARCHAR2(12 BYTE) NOT NULL CHECK (command_origin IN ('local.cli','local.http','managed.http'))
)
/
CREATE INDEX private_deletion_scope ON private_conversation_deletions(principal_id,private_space_id,conversation_id)
/
CREATE TABLE conversation_agent_session_content_deletions (
    session_id VARCHAR2(36 BYTE) NOT NULL,
    content_object_id VARCHAR2(64 BYTE) NOT NULL CHECK (REGEXP_LIKE(content_object_id,'^[0-9a-f]{64}$','c')),
    deletion_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    created_at VARCHAR2(64 BYTE) NOT NULL,
    PRIMARY KEY (session_id,content_object_id)
)
/
CREATE INDEX conversation_deletion_created ON conversation_agent_session_content_deletions(created_at,session_id,content_object_id)
/
-- Scheduling retains only content-free deleted target references.
ALTER TABLE conversation_agent_turns ADD CONSTRAINT schedule_turn_parent_key UNIQUE(turn_id, conversation_id)
/
ALTER TABLE private_conversation_deletions ADD CONSTRAINT schedule_deletion_parent_key UNIQUE(conversation_id, deletion_event_id)
/
CREATE TABLE scheduled_conversation_refs (
    conversation_id VARCHAR2(36 BYTE) PRIMARY KEY,
    creation_event_id VARCHAR2(36 BYTE) NOT NULL,
    live_conversation_id VARCHAR2(36 BYTE),
    deletion_event_id VARCHAR2(36 BYTE),
    FOREIGN KEY(creation_event_id) REFERENCES events(id),
    FOREIGN KEY(live_conversation_id) REFERENCES conversation_agent_sessions(conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_conversation_id IS NOT NULL AND live_conversation_id = conversation_id AND deletion_event_id IS NULL)
        OR (live_conversation_id IS NULL AND deletion_event_id IS NOT NULL))
)
/
CREATE TABLE scheduled_turn_refs (
    turn_id VARCHAR2(36 BYTE) PRIMARY KEY,
    conversation_id VARCHAR2(36 BYTE) NOT NULL,
    accepted_event_id VARCHAR2(36 BYTE) NOT NULL,
    live_turn_id VARCHAR2(36 BYTE),
    deletion_event_id VARCHAR2(36 BYTE),
    UNIQUE(turn_id, conversation_id),
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id),
    FOREIGN KEY(accepted_event_id) REFERENCES events(id),
    FOREIGN KEY(live_turn_id, conversation_id) REFERENCES conversation_agent_turns(turn_id, conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_turn_id IS NOT NULL AND live_turn_id = turn_id AND deletion_event_id IS NULL)
        OR (live_turn_id IS NULL AND deletion_event_id IS NOT NULL))
)
/
ALTER TABLE scheduled_tasks ADD CONSTRAINT scheduled_conversation_fk
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id)
/
ALTER TABLE scheduled_occurrences ADD CONSTRAINT occurrence_conversation_fk
    FOREIGN KEY(session_id) REFERENCES scheduled_conversation_refs(conversation_id)
/
ALTER TABLE scheduled_occurrences ADD CONSTRAINT occurrence_turn_parent_fk
    FOREIGN KEY(turn_id, session_id) REFERENCES scheduled_turn_refs(turn_id, conversation_id)
/
