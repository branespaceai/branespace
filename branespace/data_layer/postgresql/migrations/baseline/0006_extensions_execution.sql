CREATE TABLE plugin_domain_record_current (
    declaring_plugin_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(declaring_plugin_id)) > 0
        AND declaring_plugin_id = trim(declaring_plugin_id)
    ),
    record_type_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(record_type_id)) > 0
        AND record_type_id = trim(record_type_id)
    ),
    record_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(record_id)) > 0
        AND record_id = trim(record_id)
    ),
    declaration_digest TEXT COLLATE "C" NOT NULL CHECK (
        substr(declaration_digest, 1, 7) = 'sha256:'
        AND length(declaration_digest) = 71
        AND substring(declaration_digest from 8) !~ '[^0-9a-f]'
    ),
    stable_brane_type TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(stable_brane_type)) > 0
        AND stable_brane_type = trim(stable_brane_type)
    ),
    version_brane_type TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(version_brane_type)) > 0
        AND version_brane_type = trim(version_brane_type)
    ),
    revision BIGINT NOT NULL CHECK (revision > 0),
    current_version_brane_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(current_version_brane_id)) > 0
        AND current_version_brane_id = trim(current_version_brane_id)
    ),
    content_object_id TEXT COLLATE "C" NOT NULL CHECK (
        length(content_object_id) = 64
        AND content_object_id !~ '[^0-9a-f]'
    ),
    lifecycle_state TEXT COLLATE "C" NOT NULL CHECK (
        lifecycle_state IN ('active', 'tombstoned')
    ),
    label TEXT COLLATE "C" NOT NULL CHECK (
        length(label) > 0
        AND octet_length(label) <= 4096
    ),
    summary TEXT COLLATE "C" NOT NULL CHECK (octet_length(summary) <= 4096),
    semantic_text TEXT COLLATE "C" NOT NULL CHECK (
        octet_length(semantic_text) <= 2048
    ),
    created_event_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(created_event_id)) > 0
        AND created_event_id = trim(created_event_id)
    ),
    created_event_sequence BIGINT NOT NULL CHECK (created_event_sequence > 0),
    created_event_at TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(created_event_at)) > 0
        AND created_event_at = trim(created_event_at)
    ),
    changed_event_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(changed_event_id)) > 0
        AND changed_event_id = trim(changed_event_id)
    ),
    changed_event_sequence BIGINT NOT NULL CHECK (changed_event_sequence > 0),
    changed_event_at TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(changed_event_at)) > 0
        AND changed_event_at = trim(changed_event_at)
    ),
    PRIMARY KEY (declaring_plugin_id, record_type_id, record_id),
    FOREIGN KEY (record_id) REFERENCES branes(id),
    FOREIGN KEY (current_version_brane_id) REFERENCES branes(id),
    FOREIGN KEY (created_event_id) REFERENCES events(id),
    FOREIGN KEY (changed_event_id) REFERENCES events(id),
    CHECK (changed_event_sequence >= created_event_sequence)
);

CREATE INDEX plugin_domain_record_current_query_idx
ON plugin_domain_record_current (
    declaring_plugin_id,
    record_type_id,
    lifecycle_state,
    changed_event_sequence DESC,
    record_id
);

CREATE UNIQUE INDEX plugin_domain_record_current_version_idx
ON plugin_domain_record_current (current_version_brane_id);

CREATE TABLE plugin_domain_record_corpus_revision (
    singleton BIGINT NOT NULL PRIMARY KEY CHECK (singleton = 1),
    revision BIGINT NOT NULL CHECK (revision >= 0),
    latest_event_sequence BIGINT NOT NULL CHECK (latest_event_sequence >= 0)
);

INSERT INTO plugin_domain_record_corpus_revision (
    singleton,
    revision,
    latest_event_sequence
) VALUES (1, 0, 0);

CREATE TABLE plugin_domain_record_corpus_events (
    corpus_revision BIGINT PRIMARY KEY CHECK (corpus_revision BETWEEN 1 AND 9007199254740991),
    source_event_sequence BIGINT NOT NULL UNIQUE REFERENCES events(sequence)
        CHECK (source_event_sequence BETWEEN 1 AND 9007199254740991)
);

CREATE FUNCTION require_domain_record_corpus_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'domain-record corpus mappings are immutable';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM events WHERE sequence = NEW.source_event_sequence
                   AND source = 'kernel.domain_records') THEN
        RAISE EXCEPTION 'domain-record corpus mapping requires its canonical event';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER plugin_domain_record_corpus_events_guard
BEFORE INSERT OR UPDATE OR DELETE ON plugin_domain_record_corpus_events
FOR EACH ROW EXECUTE FUNCTION require_domain_record_corpus_event();

CREATE INDEX events_artifact_approval_lineage
    ON events(((payload_json::jsonb->>'approval_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.agent.computer_artifact.approval.transitioned';

CREATE UNIQUE INDEX sequential_computer_operation_move
    ON agent_run_sequential_computer_operations(move_id);

CREATE UNIQUE INDEX sequential_computer_operation_run_sequence
    ON agent_run_sequential_computer_operations(run_id, move_sequence);

CREATE UNIQUE INDEX sequential_computer_operation_allowance
    ON agent_run_sequential_computer_operations(delegation_id, allowance_ordinal);

CREATE UNIQUE INDEX sequential_computer_operation_request
    ON agent_run_sequential_computer_operations(operation_request_commitment);

CREATE UNIQUE INDEX sequential_computer_operation_intent
    ON agent_run_sequential_computer_operations(intent_event_id);

CREATE UNIQUE INDEX sequential_computer_operation_terminal
    ON agent_run_sequential_computer_operations(terminal_event_id);

CREATE INDEX events_memory_operation_lineage
    ON events(((payload_json::jsonb->>'operation_id') COLLATE "C"), event_type, sequence)
    WHERE jsonb_typeof(payload_json::jsonb->'operation_id') = 'string';

CREATE TABLE external_authorization_registration_slots (
    slot_digest TEXT COLLATE "C" PRIMARY KEY,
    revision BIGINT NOT NULL CHECK (revision >= 1),
    registration_id TEXT COLLATE "C",
    record_digest TEXT COLLATE "C",
    last_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    CHECK ((registration_id IS NULL AND record_digest IS NULL)
        OR (registration_id IS NOT NULL AND record_digest IS NOT NULL))
);

CREATE INDEX external_authorization_registration_lineage
    ON events(((payload_json::jsonb ->> 'slot_digest') COLLATE "C"), sequence)
    WHERE event_type IN (
        'kernel.connection_authorization.oauth.client_registration.published',
        'kernel.connection_authorization.oauth.client_registration.retired'
    );

CREATE UNIQUE INDEX external_authorization_registration_identity
    ON events(((payload_json::jsonb ->> 'registration_id') COLLATE "C"))
    WHERE event_type = 'kernel.connection_authorization.oauth.client_registration.published';

CREATE INDEX external_authorization_selection_lineage
    ON events(((payload_json::jsonb ->> 'slot_digest') COLLATE "C"), sequence)
    WHERE event_type IN (
        'kernel.connection_authorization.oauth.client_registration_selection.published',
        'kernel.connection_authorization.oauth.client_registration_selection.cleared'
    );

CREATE UNIQUE INDEX external_authorization_selection_identity
    ON events(((payload_json::jsonb ->> 'selection_id') COLLATE "C"))
    WHERE event_type = 'kernel.connection_authorization.oauth.client_registration_selection.published';

CREATE INDEX authorization_history_identity
    ON events(((payload_json::jsonb ->> 'authorization_id') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb ->> 'authorization_id') COLLATE "C") IS NOT NULL;

CREATE INDEX authorization_history_nested_identity
    ON events(((payload_json::jsonb #>> '{operation_record,authorization_id}') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb #>> '{operation_record,authorization_id}') COLLATE "C") IS NOT NULL;

CREATE INDEX authorization_operation_identity
    ON events(event_type, ((payload_json::jsonb ->> 'operation_id') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb ->> 'operation_id') COLLATE "C") IS NOT NULL;

CREATE INDEX authorization_operation_nested_identity
    ON events(event_type, ((payload_json::jsonb #>> '{operation_record,operation_id}') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb #>> '{operation_record,operation_id}') COLLATE "C") IS NOT NULL;

CREATE INDEX authorization_connection_history
    ON events(event_type, ((payload_json::jsonb ->> 'connection_id') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb ->> 'connection_id') COLLATE "C") IS NOT NULL;

CREATE INDEX authorization_connection_nested_history
    ON events(event_type, ((payload_json::jsonb #>> '{operation_record,connection_id}') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb #>> '{operation_record,connection_id}') COLLATE "C") IS NOT NULL;

CREATE INDEX authorization_effect_identity
    ON events(event_type, ((payload_json::jsonb ->> 'effect_id') COLLATE "C"))
    WHERE ((payload_json::jsonb ->> 'effect_id') COLLATE "C") IS NOT NULL;

CREATE INDEX authorization_callback_state
    ON events(event_type, ((payload_json::jsonb #>> '{pending_record,state_digest}') COLLATE "C"))
    WHERE ((payload_json::jsonb #>> '{pending_record,state_digest}') COLLATE "C") IS NOT NULL;

CREATE INDEX authorization_binding_history
    ON events(event_type, ((payload_json::jsonb ->> 'binding_digest') COLLATE "C"))
    WHERE ((payload_json::jsonb ->> 'binding_digest') COLLATE "C") IS NOT NULL;

CREATE INDEX authorization_catalog_resource_history
    ON events(event_type, ((payload_json::jsonb #>> '{record,authority_scope,authorization_binding_digest}') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb #>> '{record,authority_scope,authorization_binding_digest}') COLLATE "C") IS NOT NULL;

CREATE INDEX authorization_tool_resource_history
    ON events(event_type, ((payload_json::jsonb #>> '{record,approved_record,authorization_binding_digest}') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb #>> '{record,approved_record,authorization_binding_digest}') COLLATE "C") IS NOT NULL;

CREATE INDEX authorization_direct_resource_history
    ON events(event_type, ((payload_json::jsonb #>> '{protected_resource_invocation,reservation,authority_scope,authorization_binding_digest}') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb #>> '{protected_resource_invocation,reservation,authority_scope,authorization_binding_digest}') COLLATE "C") IS NOT NULL;

CREATE INDEX authorization_invocation_history
    ON events(event_type, ((payload_json::jsonb ->> 'invocation_id') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb ->> 'invocation_id') COLLATE "C") IS NOT NULL;

CREATE INDEX events_authorization_recipient_binding_lookup
    ON events (event_type, ((payload_json::jsonb->>'authorization_binding_digest') COLLATE "C"), sequence);

CREATE TABLE routing_profiles (
    profile_id TEXT COLLATE "C" PRIMARY KEY,
    revision TEXT COLLATE "C" NOT NULL UNIQUE,
    status TEXT COLLATE "C" NOT NULL CHECK (status IN ('active','deleted')),
    created_at TEXT COLLATE "C" NOT NULL,
    updated_at TEXT COLLATE "C" NOT NULL,
    deleted_at TEXT COLLATE "C",
    display_name TEXT COLLATE "C" NOT NULL CHECK (octet_length(display_name) BETWEEN 1 AND 128),
    router_provider_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(router_provider_id) BETWEEN 1 AND 255),
    router_plugin_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(router_plugin_id) BETWEEN 1 AND 255),
    router_manifest_digest TEXT COLLATE "C" NOT NULL CHECK (octet_length(router_manifest_digest) BETWEEN 1 AND 71),
    router_runtime_artifact_revision TEXT COLLATE "C" NOT NULL CHECK (octet_length(router_runtime_artifact_revision) BETWEEN 1 AND 255),
    router_settings_revision TEXT COLLATE "C" CHECK (octet_length(router_settings_revision) BETWEEN 1 AND 255),
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE,
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (updated_at>=created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR (status='deleted' AND deleted_at IS NOT NULL AND deleted_at=updated_at))
);

CREATE INDEX routing_profile_events ON events (
    source, ((payload_json::jsonb->>'profile_id') COLLATE "C"), sequence
) WHERE source = 'kernel.profile.routing_presets';

CREATE TABLE scheduled_tasks (
    schedule_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    revision BIGINT NOT NULL CHECK (revision > 0),
    definition_id TEXT COLLATE "C" NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('active','paused','completed','missed','deleted')),
    next_at TEXT COLLATE "C", conversation_id TEXT COLLATE "C", reason TEXT,
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    FOREIGN KEY(schedule_id, definition_id)
        REFERENCES scheduled_task_definitions(schedule_id, definition_id),
    CHECK (state != 'active' OR next_at IS NOT NULL)
);

CREATE INDEX scheduled_current_time ON scheduled_tasks(next_at, schedule_id);

CREATE INDEX scheduled_occurrence_turn ON scheduled_occurrences(turn_id);

CREATE INDEX scheduled_canonical_identity ON events (
    event_type, ((payload_json::jsonb->>'schedule_id') COLLATE "C"), sequence
) WHERE event_type IN ('kernel.scheduling.schedule','kernel.scheduling.definition');

CREATE INDEX scheduled_canonical_occurrence ON events (
    event_type, ((payload_json::jsonb->>'occurrence_id') COLLATE "C"), sequence
) WHERE event_type = 'kernel.scheduling.occurrence';

ALTER TABLE conversation_agent_turns ADD CONSTRAINT schedule_turn_parent_key UNIQUE(turn_id, conversation_id);

ALTER TABLE private_conversation_deletions ADD CONSTRAINT schedule_deletion_parent_key UNIQUE(conversation_id, deletion_event_id);

CREATE TABLE scheduled_conversation_refs (
    conversation_id TEXT COLLATE "C" PRIMARY KEY,
    creation_event_id TEXT COLLATE "C" NOT NULL,
    live_conversation_id TEXT COLLATE "C",
    deletion_event_id TEXT COLLATE "C",
    FOREIGN KEY(creation_event_id) REFERENCES events(id),
    FOREIGN KEY(live_conversation_id) REFERENCES conversation_agent_sessions(conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_conversation_id IS NOT NULL AND live_conversation_id = conversation_id AND deletion_event_id IS NULL)
        OR (live_conversation_id IS NULL AND deletion_event_id IS NOT NULL))
);

CREATE TABLE scheduled_turn_refs (
    turn_id TEXT COLLATE "C" PRIMARY KEY,
    conversation_id TEXT COLLATE "C" NOT NULL,
    accepted_event_id TEXT COLLATE "C" NOT NULL,
    live_turn_id TEXT COLLATE "C",
    deletion_event_id TEXT COLLATE "C",
    UNIQUE(turn_id, conversation_id),
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id),
    FOREIGN KEY(accepted_event_id) REFERENCES events(id),
    FOREIGN KEY(live_turn_id, conversation_id) REFERENCES conversation_agent_turns(turn_id, conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_turn_id IS NOT NULL AND live_turn_id = turn_id AND deletion_event_id IS NULL)
        OR (live_turn_id IS NULL AND deletion_event_id IS NOT NULL))
);

ALTER TABLE scheduled_tasks ADD CONSTRAINT scheduled_conversation_fk
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id);

ALTER TABLE scheduled_occurrences ADD CONSTRAINT occurrence_conversation_fk
    FOREIGN KEY(session_id) REFERENCES scheduled_conversation_refs(conversation_id);

ALTER TABLE scheduled_occurrences ADD CONSTRAINT occurrence_turn_parent_fk
    FOREIGN KEY(turn_id, session_id) REFERENCES scheduled_turn_refs(turn_id, conversation_id);

CREATE INDEX remote_channel_record_events_idx
    ON events(source, ((payload_json::jsonb #>> '{record_id}') COLLATE "C"), sequence)
    WHERE source = 'kernel.remote_channels';

CREATE UNIQUE INDEX direct_challenge_authority ON computer_supervised_challenges(authority_id);

CREATE UNIQUE INDEX direct_challenge_operation ON computer_supervised_challenges(operation_id);

CREATE UNIQUE INDEX direct_authority_challenge ON computer_supervised_authorities(challenge_id);

CREATE UNIQUE INDEX direct_authority_operation ON computer_supervised_authorities(operation_id);

CREATE UNIQUE INDEX direct_authority_digest ON computer_supervised_authorities(authority_digest);

CREATE UNIQUE INDEX direct_operation_challenge ON computer_execution_operations(challenge_id);

CREATE UNIQUE INDEX direct_operation_authority ON computer_execution_operations(authority_id);

CREATE UNIQUE INDEX direct_operation_intent ON computer_execution_operations(intent_event_id);

CREATE UNIQUE INDEX direct_operation_terminal ON computer_execution_operations(terminal_event_id);

CREATE UNIQUE INDEX direct_operation_unresolved ON computer_execution_operations(physical_resource_lock_id) WHERE state = 'intent_recorded';

CREATE TABLE memory_revectorization_job_authorizations (
    creation_order BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE,
    job_id TEXT COLLATE "C" NOT NULL PRIMARY KEY REFERENCES jobs(id) CHECK (job_id <> '' AND job_id = btrim(job_id)),
    provider_id TEXT COLLATE "C" NOT NULL CHECK (provider_id <> '' AND provider_id = btrim(provider_id)),
    provider_plugin_id TEXT COLLATE "C" NOT NULL CHECK (provider_plugin_id <> '' AND provider_plugin_id = btrim(provider_plugin_id)),
    memory_scope_id TEXT COLLATE "C" NOT NULL CHECK (memory_scope_id <> '' AND memory_scope_id = btrim(memory_scope_id)),
    created_at TEXT COLLATE "C" NOT NULL CHECK (created_at <> '' AND created_at = btrim(created_at)),
    updated_at TEXT COLLATE "C" NOT NULL CHECK (updated_at <> '' AND updated_at = btrim(updated_at)),
    authorization_digest TEXT COLLATE "C" NOT NULL CHECK (authorization_digest ~ '^sha256:[0-9a-f]{64}$'),
    provider_activated_manifest_digest TEXT COLLATE "C" NOT NULL CHECK (provider_activated_manifest_digest ~ '^sha256:[0-9a-f]{64}$'),
    provider_runtime_artifact_revision TEXT COLLATE "C" NOT NULL CHECK (provider_runtime_artifact_revision ~ '^sha256:[0-9a-f]{64}$'),
    memory_scope_digest TEXT COLLATE "C" NOT NULL CHECK (memory_scope_digest ~ '^sha256:[0-9a-f]{64}$'),
    authority_scope_digest TEXT COLLATE "C" NOT NULL CHECK (authority_scope_digest ~ '^sha256:[0-9a-f]{64}$'),
    binding_digest TEXT COLLATE "C" NOT NULL CHECK (binding_digest ~ '^sha256:[0-9a-f]{64}$'),
    last_acquired_at TEXT COLLATE "C" CHECK (last_acquired_at IS NULL OR (last_acquired_at <> '' AND last_acquired_at = btrim(last_acquired_at))),
    cancel_requested_at TEXT COLLATE "C" CHECK (cancel_requested_at IS NULL OR (cancel_requested_at <> '' AND cancel_requested_at = btrim(cancel_requested_at))),
    cutover_reserved_at TEXT COLLATE "C" CHECK (cutover_reserved_at IS NULL OR (cutover_reserved_at <> '' AND cutover_reserved_at = btrim(cutover_reserved_at))),
    invalidated_at TEXT COLLATE "C" CHECK (invalidated_at IS NULL OR (invalidated_at <> '' AND invalidated_at = btrim(invalidated_at))),
    authority_scope_schema_id TEXT NOT NULL CHECK (authority_scope_schema_id = 'memory.revectorize.authority_scope.v1'),
    binding_schema_id TEXT NOT NULL CHECK (binding_schema_id = 'memory.revectorize.binding.v1'),
    authorization_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('active', 'cancel_requested', 'cutover_reserved', 'invalidated')),
    acquisition_generation BIGINT NOT NULL DEFAULT 0 CHECK (acquisition_generation >= 0),
    CHECK ((acquisition_generation = 0 AND last_acquired_at IS NULL)
        OR (acquisition_generation > 0 AND last_acquired_at IS NOT NULL)),
    CHECK ((state = 'active' AND cancel_requested_at IS NULL
            AND cutover_reserved_at IS NULL AND invalidated_at IS NULL)
        OR (state = 'cancel_requested' AND cancel_requested_at IS NOT NULL
            AND cutover_reserved_at IS NULL AND invalidated_at IS NULL)
        OR (state = 'cutover_reserved' AND cancel_requested_at IS NULL
            AND cutover_reserved_at IS NOT NULL AND invalidated_at IS NULL)
        OR (state = 'invalidated' AND invalidated_at IS NOT NULL
            AND NOT (cancel_requested_at IS NOT NULL AND cutover_reserved_at IS NOT NULL))),
    CHECK ((jsonb_typeof(authorization_json::jsonb) = 'object'
        AND authorization_json::jsonb->>'schema_id' = 'memory.revectorize.job_authorization.v1'
        AND authorization_json::jsonb->>'job_type' = 'memory.revectorize.v1'
        AND (authorization_json::jsonb #>> '{job_id}') COLLATE "C" = job_id
        AND (authorization_json::jsonb #>> '{provider,provider_id}') COLLATE "C" = provider_id
        AND (authorization_json::jsonb #>> '{provider,provider_plugin_id}') COLLATE "C" = provider_plugin_id
        AND (authorization_json::jsonb #>> '{provider,activated_manifest_digest}') COLLATE "C" = provider_activated_manifest_digest
        AND (authorization_json::jsonb #>> '{provider,runtime_artifact_revision}') COLLATE "C" = provider_runtime_artifact_revision
        AND (authorization_json::jsonb #>> '{memory_scope,memory_scope_id}') COLLATE "C" = memory_scope_id
        AND (authorization_json::jsonb #>> '{memory_scope,digest}') COLLATE "C" = memory_scope_digest
        AND (authorization_json::jsonb #>> '{authority_scope,schema_id}') COLLATE "C" = authority_scope_schema_id
        AND (authorization_json::jsonb #>> '{authority_scope,digest}') COLLATE "C" = authority_scope_digest
        AND (authorization_json::jsonb #>> '{binding,schema_id}') COLLATE "C" = binding_schema_id
        AND (authorization_json::jsonb #>> '{binding,digest}') COLLATE "C" = binding_digest
    ) IS TRUE)
);

CREATE UNIQUE INDEX memory_one_live_build_per_corpus
ON memory_revectorization_job_authorizations (provider_plugin_id, memory_scope_id)
WHERE state <> 'invalidated';

CREATE INDEX memory_authorizations_state
ON memory_revectorization_job_authorizations (state, updated_at, job_id);

CREATE INDEX memory_authorizations_latest
ON memory_revectorization_job_authorizations (provider_id, memory_scope_id, created_at DESC, creation_order DESC);

CREATE FUNCTION memory_authorization_insert_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.state <> 'active' OR NEW.acquisition_generation <> 0
        OR NEW.last_acquired_at IS NOT NULL OR NEW.cancel_requested_at IS NOT NULL
        OR NEW.cutover_reserved_at IS NOT NULL OR NEW.invalidated_at IS NOT NULL
        OR NEW.created_at IS DISTINCT FROM NEW.updated_at THEN
        RAISE EXCEPTION 'Memory authorization must begin active' USING ERRCODE = '23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM jobs WHERE id = NEW.job_id AND job_type = 'memory.revectorize.v1'
          AND state IN ('queued', 'running')
          AND payload_json::jsonb->>'schema_id' = 'memory.revectorize.job_metadata.v1'
          AND payload_json::jsonb->'job_type' = NEW.authorization_json::jsonb->'job_type'
          AND payload_json::jsonb->'provider' = NEW.authorization_json::jsonb->'provider'
          AND payload_json::jsonb->'memory_scope' = NEW.authorization_json::jsonb->'memory_scope'
          AND payload_json::jsonb->'target_embedding' = NEW.authorization_json::jsonb->'target_embedding'
          AND payload_json::jsonb->'desired_settings_revision' = NEW.authorization_json::jsonb->'desired_settings_revision'
          AND payload_json::jsonb->'binding' = NEW.authorization_json::jsonb->'binding'
          AND payload_json::jsonb->'authority_scope' = NEW.authorization_json::jsonb->'authority_scope'
    ) THEN
        RAISE EXCEPTION 'Memory authorization Job mismatch' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER memory_authorization_insert_guard BEFORE INSERT
ON memory_revectorization_job_authorizations
FOR EACH ROW EXECUTE FUNCTION memory_authorization_insert_guard();

CREATE FUNCTION memory_authorization_identity_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Memory authorizations cannot be deleted' USING ERRCODE = '23514';
    END IF;
    IF (to_jsonb(NEW) - ARRAY['state','acquisition_generation','updated_at',
            'last_acquired_at','cancel_requested_at','cutover_reserved_at','invalidated_at'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['state','acquisition_generation','updated_at',
            'last_acquired_at','cancel_requested_at','cutover_reserved_at','invalidated_at']) THEN
        RAISE EXCEPTION 'Memory authorization identity is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER memory_authorization_identity_guard BEFORE UPDATE OR DELETE
ON memory_revectorization_job_authorizations
FOR EACH ROW EXECUTE FUNCTION memory_authorization_identity_guard();

CREATE FUNCTION memory_authorization_transition_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT (OLD.state = 'active' AND NEW.state IN ('cancel_requested', 'invalidated'))
       AND NOT (OLD.state IN ('cancel_requested', 'cutover_reserved') AND NEW.state = 'invalidated')
       AND NOT (OLD.state = 'active' AND NEW.state = 'cutover_reserved' AND EXISTS (
          SELECT 1 FROM settings WHERE scope_type = 'plugin' AND scope_id = OLD.provider_plugin_id
            AND key = 'kernel.plugin_settings.document.v1'
            AND jsonb_typeof(value_json::jsonb) = 'object'
            AND jsonb_typeof(value_json::jsonb->'revision') = 'string'
            AND (value_json::jsonb->>'revision') COLLATE "C" =
                (OLD.authorization_json::jsonb->>'desired_settings_revision') COLLATE "C"
       )) THEN
        RAISE EXCEPTION 'invalid Memory authorization transition' USING ERRCODE = '23514';
    END IF;
    IF NEW.acquisition_generation IS DISTINCT FROM OLD.acquisition_generation
       OR NEW.last_acquired_at IS DISTINCT FROM OLD.last_acquired_at THEN
        RAISE EXCEPTION 'Memory transition cannot acquire authority' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER memory_authorization_transition_guard BEFORE UPDATE OF state
ON memory_revectorization_job_authorizations
FOR EACH ROW EXECUTE FUNCTION memory_authorization_transition_guard();

CREATE FUNCTION memory_authorization_timestamp_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT (OLD.state = 'active' AND NEW.state = 'cancel_requested'
        AND OLD.cancel_requested_at IS NULL AND NEW.cancel_requested_at IS NOT NULL
        AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
       AND NOT (OLD.state = 'active' AND NEW.state = 'cutover_reserved'
        AND OLD.cutover_reserved_at IS NULL AND NEW.cutover_reserved_at IS NOT NULL
        AND NEW.cancel_requested_at IS NULL AND NEW.invalidated_at IS NULL)
       AND NOT (OLD.state IN ('active', 'cancel_requested', 'cutover_reserved')
        AND NEW.state = 'invalidated' AND OLD.invalidated_at IS NULL
        AND NEW.invalidated_at IS NOT NULL
        AND NEW.cancel_requested_at IS NOT DISTINCT FROM OLD.cancel_requested_at
        AND NEW.cutover_reserved_at IS NOT DISTINCT FROM OLD.cutover_reserved_at) THEN
        RAISE EXCEPTION 'invalid Memory authorization timestamps' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER memory_authorization_timestamp_guard
BEFORE UPDATE OF cancel_requested_at, cutover_reserved_at, invalidated_at
ON memory_revectorization_job_authorizations
FOR EACH ROW EXECUTE FUNCTION memory_authorization_timestamp_guard();

CREATE FUNCTION memory_authorization_acquisition_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT (OLD.state <> 'invalidated' AND NEW.state = OLD.state
        AND NEW.acquisition_generation = OLD.acquisition_generation + 1
        AND NEW.last_acquired_at IS NOT NULL
        AND NEW.cancel_requested_at IS NOT DISTINCT FROM OLD.cancel_requested_at
        AND NEW.cutover_reserved_at IS NOT DISTINCT FROM OLD.cutover_reserved_at
        AND NEW.invalidated_at IS NOT DISTINCT FROM OLD.invalidated_at
        AND EXISTS (SELECT 1 FROM jobs WHERE id = OLD.job_id
            AND job_type = 'memory.revectorize.v1' AND state IN ('queued', 'running'))) THEN
        RAISE EXCEPTION 'invalid Memory authorization acquisition' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER memory_authorization_acquisition_guard
BEFORE UPDATE OF acquisition_generation, last_acquired_at
ON memory_revectorization_job_authorizations
FOR EACH ROW EXECUTE FUNCTION memory_authorization_acquisition_guard();

CREATE FUNCTION memory_job_identity_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM memory_revectorization_job_authorizations WHERE job_id = OLD.id)
       AND (NEW.id IS DISTINCT FROM OLD.id OR NEW.job_type IS DISTINCT FROM OLD.job_type
            OR NEW.payload_json IS DISTINCT FROM OLD.payload_json) THEN
        RAISE EXCEPTION 'authorized Memory Job identity is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER memory_job_identity_guard BEFORE UPDATE OF id, job_type, payload_json ON jobs
FOR EACH ROW EXECUTE FUNCTION memory_job_identity_guard();

CREATE FUNCTION memory_job_terminal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.state IN ('completed', 'failed', 'cancelled') THEN
        IF TG_OP = 'INSERT' AND NEW.job_type = 'memory.revectorize.v1' THEN
            RAISE EXCEPTION 'Memory Job cannot begin terminal' USING ERRCODE = '23514';
        ELSIF TG_OP = 'UPDATE'
          AND (OLD.job_type = 'memory.revectorize.v1' OR NEW.job_type = 'memory.revectorize.v1')
          AND NOT EXISTS (SELECT 1 FROM memory_revectorization_job_authorizations
                          WHERE job_id = OLD.id AND state = 'invalidated') THEN
            RAISE EXCEPTION 'Memory authorization must be invalidated first' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER memory_job_terminal_guard BEFORE INSERT OR UPDATE OF state ON jobs
FOR EACH ROW EXECUTE FUNCTION memory_job_terminal_guard();

CREATE FUNCTION memory_cutover_settings_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') AND OLD.scope_type = 'plugin'
       AND OLD.key = 'kernel.plugin_settings.document.v1'
       AND EXISTS (SELECT 1 FROM memory_revectorization_job_authorizations
                   WHERE provider_plugin_id = OLD.scope_id AND state = 'cutover_reserved') THEN
        RAISE EXCEPTION 'Memory cutover reserves plugin settings' USING ERRCODE = '23514';
    END IF;
    IF TG_OP IN ('UPDATE', 'INSERT') AND NEW.scope_type = 'plugin'
       AND NEW.key = 'kernel.plugin_settings.document.v1'
       AND EXISTS (SELECT 1 FROM memory_revectorization_job_authorizations
                   WHERE provider_plugin_id = NEW.scope_id AND state = 'cutover_reserved') THEN
        RAISE EXCEPTION 'Memory cutover reserves plugin settings' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER memory_cutover_settings_guard
BEFORE INSERT OR DELETE OR UPDATE OF scope_type, scope_id, key, value_json ON settings
FOR EACH ROW EXECUTE FUNCTION memory_cutover_settings_guard();

ALTER TABLE conversation_agent_turns ADD CONSTRAINT conversation_agent_turns_execution_profile_check
    CHECK (execution_profile IN (
        'agent.run.single_move.model_only.v1',
        'agent.run.single_move.contextual.v1',
        'agent.run.single_move.conversation_history.model_only.v1',
        'agent.run.single_move.conversation_history.contextual.v1',
        'agent.run.sequential.conversation_function_tools_trusted_host.v1',
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4',
        'agent.run.sequential.conversation_tools_trusted_host.v4',
        'agent.run.sequential.conversation_contextual_tools_trusted_host.v5'
    ));

ALTER TABLE conversation_agent_turns ADD CONSTRAINT conversation_agent_turns_web_presenter_session_id_check
    CHECK (web_presenter_session_id IS NULL OR (
        web_presenter_session_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
        AND command_origin = 'local.http'
        AND execution_profile IN (
            'agent.run.sequential.conversation_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4',
            'agent.run.sequential.conversation_tools_trusted_host.v4',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v5'
        )
    ));
