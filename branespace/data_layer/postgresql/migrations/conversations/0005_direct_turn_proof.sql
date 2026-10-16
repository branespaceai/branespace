-- Direct model-only turn persistence. This is not the full conversation runtime profile.
CREATE TABLE agent_run_model_only_composition_presets (
    preset_id TEXT COLLATE "C" PRIMARY KEY CHECK (preset_id ~ '^preset_[0-9a-f]{32}$'),
    display_name TEXT NOT NULL CHECK (octet_length(display_name) BETWEEN 1 AND 128 AND display_name = btrim(display_name)),
    agent_provider_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(agent_provider_id) BETWEEN 1 AND 255 AND agent_provider_id = btrim(agent_provider_id)),
    agent_provider_plugin_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(agent_provider_plugin_id) BETWEEN 1 AND 255 AND agent_provider_plugin_id = btrim(agent_provider_plugin_id)),
    model_provider_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(model_provider_id) BETWEEN 1 AND 255 AND model_provider_id = btrim(model_provider_id)),
    model_provider_plugin_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(model_provider_plugin_id) BETWEEN 1 AND 255 AND model_provider_plugin_id = btrim(model_provider_plugin_id)),
    model_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(model_id) BETWEEN 1 AND 255 AND model_id = btrim(model_id)),
    revision TEXT COLLATE "C" NOT NULL UNIQUE CHECK (revision ~ '^rev_[0-9a-f]{32}$'),
    status TEXT NOT NULL CHECK (status IN ('active', 'deleted')),
    created_at TEXT NOT NULL CHECK (created_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    updated_at TEXT NOT NULL CHECK (updated_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    deleted_at TEXT CHECK (deleted_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    CHECK (updated_at >= created_at),
    CHECK ((status = 'active' AND deleted_at IS NULL) OR (status = 'deleted' AND deleted_at IS NOT NULL AND deleted_at >= created_at))
);
CREATE INDEX model_only_presets_status_updated_idx ON agent_run_model_only_composition_presets(status, updated_at, preset_id);
CREATE TABLE agent_run_model_only_composition_preset_default (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    preset_id TEXT COLLATE "C" NOT NULL REFERENCES agent_run_model_only_composition_presets(preset_id),
    preset_revision TEXT COLLATE "C" NOT NULL CHECK (preset_revision ~ '^rev_[0-9a-f]{32}$'),
    set_at TEXT NOT NULL CHECK (set_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$')
);
CREATE TABLE conversation_agent_turns (
    turn_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    conversation_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    submitted_message_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES branes(id),
    submitted_content_object_id TEXT COLLATE "C" NOT NULL CHECK (submitted_content_object_id ~ '^[0-9a-f]{64}$'),
    preset_id TEXT COLLATE "C" NOT NULL CHECK (preset_id ~ '^preset_[0-9a-f]{32}$'),
    preset_revision TEXT COLLATE "C" NOT NULL CHECK (preset_revision ~ '^rev_[0-9a-f]{32}$'),
    preset_display_name TEXT NOT NULL CHECK (octet_length(preset_display_name) BETWEEN 1 AND 128 AND preset_display_name = btrim(preset_display_name)),
    agent_provider_id TEXT COLLATE "C" NOT NULL,
    agent_provider_plugin_id TEXT COLLATE "C" NOT NULL,
    conversation_authority_agent_provider_id TEXT COLLATE "C" NOT NULL,
    conversation_authority_agent_provider_plugin_id TEXT COLLATE "C" NOT NULL,
    web_presenter_session_id TEXT CHECK (web_presenter_session_id IS NULL),
    model_provider_id TEXT COLLATE "C" NOT NULL,
    model_provider_plugin_id TEXT COLLATE "C" NOT NULL,
    model_id TEXT COLLATE "C" NOT NULL,
    execution_profile TEXT NOT NULL CHECK (execution_profile = 'agent.run.single_move.model_only.v1'),
    state TEXT NOT NULL CHECK (state IN ('queued','running','cancellation_requested','cancelled','completed','failed','outcome_unknown')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    command_origin TEXT NOT NULL CHECK (command_origin IN ('local.cli','local.http','remote.channel','managed.http')),
    claimed_generation_id TEXT COLLATE "C" CHECK (claimed_generation_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
    agent_run_invocation_id TEXT COLLATE "C" CHECK (agent_run_invocation_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
    job_id TEXT COLLATE "C" REFERENCES jobs(id),
    run_id TEXT COLLATE "C" REFERENCES runs(id),
    move_id TEXT COLLATE "C" REFERENCES moves(id),
    output_message_id TEXT COLLATE "C" UNIQUE REFERENCES branes(id),
    output_content_object_id TEXT COLLATE "C" CHECK (output_content_object_id ~ '^[0-9a-f]{64}$'),
    accepted_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    accepted_event_sequence BIGINT NOT NULL UNIQUE CHECK (accepted_event_sequence >= 1),
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    latest_event_sequence BIGINT NOT NULL CHECK (latest_event_sequence >= accepted_event_sequence),
    reason_code TEXT NOT NULL CHECK (reason_code ~ '^[a-z][a-z0-9_]{0,63}$'),
    reason TEXT NOT NULL CHECK (octet_length(reason) BETWEEN 1 AND 256 AND reason = btrim(reason)),
    created_at TEXT NOT NULL CHECK (created_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    updated_at TEXT NOT NULL CHECK (updated_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    started_at TEXT CHECK (started_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    terminal_at TEXT CHECK (terminal_at ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'),
    CHECK (updated_at >= created_at AND (started_at IS NULL OR started_at >= created_at)
        AND (terminal_at IS NULL OR terminal_at >= COALESCE(started_at, created_at))),
    CHECK (
        (state = 'queued' AND claimed_generation_id IS NULL AND agent_run_invocation_id IS NULL
            AND job_id IS NULL AND run_id IS NULL AND move_id IS NULL AND output_message_id IS NULL
            AND output_content_object_id IS NULL AND started_at IS NULL AND terminal_at IS NULL)
        OR (state IN ('running','cancellation_requested') AND claimed_generation_id IS NOT NULL
            AND output_message_id IS NULL AND output_content_object_id IS NULL AND started_at IS NOT NULL AND terminal_at IS NULL)
        OR (state = 'completed' AND claimed_generation_id IS NOT NULL AND agent_run_invocation_id IS NOT NULL
            AND job_id IS NOT NULL AND run_id IS NOT NULL AND move_id IS NOT NULL AND output_message_id IS NOT NULL
            AND output_content_object_id IS NOT NULL AND started_at IS NOT NULL AND terminal_at IS NOT NULL)
        OR (state IN ('failed','outcome_unknown') AND claimed_generation_id IS NOT NULL
            AND output_message_id IS NULL AND output_content_object_id IS NULL AND started_at IS NOT NULL AND terminal_at IS NOT NULL)
        OR (state = 'cancelled' AND output_message_id IS NULL AND output_content_object_id IS NULL AND terminal_at IS NOT NULL
            AND ((claimed_generation_id IS NULL AND started_at IS NULL) OR (claimed_generation_id IS NOT NULL AND started_at IS NOT NULL)))
    )
);
ALTER TABLE conversation_agent_turns ADD CHECK (
    octet_length(agent_provider_id) BETWEEN 1 AND 255 AND agent_provider_id = btrim(agent_provider_id)
    AND octet_length(agent_provider_plugin_id) BETWEEN 1 AND 255 AND agent_provider_plugin_id = btrim(agent_provider_plugin_id)
    AND octet_length(conversation_authority_agent_provider_id) BETWEEN 1 AND 255 AND conversation_authority_agent_provider_id = btrim(conversation_authority_agent_provider_id)
    AND octet_length(conversation_authority_agent_provider_plugin_id) BETWEEN 1 AND 255 AND conversation_authority_agent_provider_plugin_id = btrim(conversation_authority_agent_provider_plugin_id)
    AND octet_length(model_provider_id) BETWEEN 1 AND 255 AND model_provider_id = btrim(model_provider_id)
    AND octet_length(model_provider_plugin_id) BETWEEN 1 AND 255 AND model_provider_plugin_id = btrim(model_provider_plugin_id)
    AND octet_length(model_id) BETWEEN 1 AND 255 AND model_id = btrim(model_id)
    AND conversation_authority_agent_provider_plugin_id = agent_provider_plugin_id
);
CREATE UNIQUE INDEX conversation_turn_one_active_idx ON conversation_agent_turns(conversation_id)
WHERE state IN ('queued','running','cancellation_requested');
CREATE INDEX conversation_turn_sequence_idx ON conversation_agent_turns(conversation_id, accepted_event_sequence);
-- Existing intake projections are read only in this proof. Their owners are not
-- composed for mutation; direct submissions reject reserved/active intake.
CREATE TABLE conversation_routing_attempts (
    attempt_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    conversation_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    request_key_digest TEXT COLLATE "C" NOT NULL UNIQUE,
    state TEXT NOT NULL, revision BIGINT NOT NULL CHECK (revision > 0),
    turn_id TEXT COLLATE "C" UNIQUE REFERENCES branes(id),
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object')
);
CREATE UNIQUE INDEX conversation_routing_active ON conversation_routing_attempts(conversation_id)
WHERE state IN ('reserved','classifying','selected','dispatching');
CREATE TABLE conversation_pending_inputs (
    input_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    session_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    mode TEXT NOT NULL CHECK (mode IN ('queue','steer')),
    revision BIGINT NOT NULL CHECK (revision > 0),
    state TEXT NOT NULL CHECK (state IN ('pending','dispatching','running','applied','held','completed','removed')),
    position BIGINT NOT NULL CHECK (position > 0), command_object_id TEXT NOT NULL,
    request_digest TEXT NOT NULL, target_turn_id TEXT COLLATE "C" REFERENCES branes(id),
    turn_id TEXT COLLATE "C" REFERENCES branes(id), reason TEXT,
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id)
);
CREATE TABLE scheduled_task_definitions (
    definition_id TEXT COLLATE "C" PRIMARY KEY REFERENCES events(id),
    schedule_id TEXT COLLATE "C" NOT NULL, content_object_id TEXT COLLATE "C" NOT NULL,
    UNIQUE(schedule_id, definition_id)
);
CREATE TABLE scheduled_occurrences (
    occurrence_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    definition_id TEXT COLLATE "C" NOT NULL REFERENCES scheduled_task_definitions(definition_id),
    revision BIGINT NOT NULL CHECK (revision > 0), due_at TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('claimed','running','completed','failed','cancelled','outcome_unknown','skipped')),
    session_id TEXT COLLATE "C", turn_id TEXT COLLATE "C", reason TEXT,
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id), UNIQUE(definition_id, due_at),
    CHECK(turn_id IS NULL OR session_id IS NOT NULL)
);
CREATE INDEX direct_pending_session ON conversation_pending_inputs(session_id);
CREATE INDEX direct_occurrence_session ON scheduled_occurrences(session_id);
