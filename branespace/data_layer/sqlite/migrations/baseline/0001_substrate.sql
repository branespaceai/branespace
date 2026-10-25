-- Fresh-install baseline: substrate.
-- Definitions preserve the completed private pre-release schema.

CREATE TABLE branes (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0 AND id = trim(id)),
    brane_type TEXT NOT NULL CHECK (
        length(trim(brane_type)) > 0
        AND brane_type = trim(brane_type)
    ),
    source_event_id TEXT NOT NULL CHECK (
        length(trim(source_event_id)) > 0
        AND source_event_id = trim(source_event_id)
    ),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX branes_type_created_idx
ON branes (brane_type, created_at);

CREATE TRIGGER branes_relation_participants_delete_guard
BEFORE DELETE ON branes
WHEN EXISTS (
    SELECT 1
    FROM relation_participants
    WHERE target_type = 'brane'
        AND target_id = OLD.id
)
BEGIN
    SELECT RAISE(ABORT, 'brane is referenced by relation participant');
END;

CREATE TRIGGER branes_relation_participants_update_guard
BEFORE UPDATE OF id ON branes
WHEN EXISTS (
    SELECT 1
    FROM relation_participants
    WHERE target_type = 'brane'
        AND target_id = OLD.id
)
BEGIN
    SELECT RAISE(ABORT, 'brane is referenced by relation participant');
END;

CREATE TABLE core_history_deletion_exclusions (
    history_id TEXT NOT NULL REFERENCES branes(id),
    conversation_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    payload_digest TEXT NOT NULL CHECK (
        length(payload_digest)=64 AND payload_digest NOT GLOB '*[^0-9a-f]*'
    ),
    PRIMARY KEY (history_id, conversation_id)
);

CREATE TRIGGER core_history_exclusions_no_delete
BEFORE DELETE ON core_history_deletion_exclusions
BEGIN SELECT RAISE(ABORT, 'Core deletion exclusions are append-only'); END;

CREATE TRIGGER core_history_exclusions_no_update
BEFORE UPDATE ON core_history_deletion_exclusions
BEGIN SELECT RAISE(ABORT, 'Core deletion exclusions are append-only'); END;

CREATE TABLE core_storage_history_receipts (
    receipt_id TEXT PRIMARY KEY NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('anchor', 'history')),
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    payload_digest TEXT NOT NULL CHECK (
        length(payload_digest) = 64 AND payload_digest NOT GLOB '*[^0-9a-f]*'
    )
);

CREATE TRIGGER core_history_receipts_no_delete
BEFORE DELETE ON core_storage_history_receipts
BEGIN
    SELECT RAISE(ABORT, 'Core history receipts are append-only');
END;

CREATE TRIGGER core_history_receipts_no_update
BEFORE UPDATE ON core_storage_history_receipts
BEGIN
    SELECT RAISE(ABORT, 'Core history receipts are append-only');
END;

CREATE TABLE events (
    sequence INTEGER PRIMARY KEY CHECK (sequence > 0),
    id TEXT NOT NULL UNIQUE CHECK (length(trim(id)) > 0 AND id = trim(id)),
    event_type TEXT NOT NULL CHECK (
        length(trim(event_type)) > 0
        AND event_type = trim(event_type)
    ),
    actor_id TEXT CHECK (
        actor_id IS NULL
        OR (
            typeof(actor_id) = 'text'
            AND length(actor_id) > 0
            AND actor_id = trim(actor_id)
        )
    ),
    source TEXT NOT NULL CHECK (length(trim(source)) > 0 AND source = trim(source)),
    payload_json TEXT NOT NULL CHECK (
        json_valid(payload_json)
        AND json_type(payload_json) = 'object'
    ),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX agent_tool_approval_event_lineage
    ON events(json_extract(payload_json, '$.approval_id'), sequence)
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.operation_approval.transitioned';

CREATE INDEX agent_tool_catalog_operation_lineage
ON events (json_extract(payload_json, '$.operation_id'), sequence)
WHERE event_type IN (
    'kernel.agent_tool.catalog.reserved',
    'kernel.agent_tool.catalog.dispatch_started',
    'kernel.agent_tool.catalog.observed',
    'kernel.agent_tool.catalog.rejected'
);

CREATE UNIQUE INDEX agent_tool_invocation_approval_consumption
    ON events(json_extract(payload_json, '$.record.approved_record.approval_id'))
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.invocation.reserved';

CREATE UNIQUE INDEX agent_tool_invocation_call_reservation
    ON events(json_extract(payload_json, '$.run_id'), json_extract(payload_json, '$.call_ordinal'))
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.invocation.reserved';

CREATE INDEX agent_tool_invocation_event_lineage
    ON events(json_extract(payload_json, '$.invocation_id'), sequence)
    WHERE source = 'kernel.agent_tools' AND event_type IN (
        'kernel.agent_tool.invocation.reserved',
        'kernel.agent_tool.invocation.dispatch_started',
        'kernel.agent_tool.invocation.settled'
    );

CREATE UNIQUE INDEX agent_tool_invocation_identity_reservation
    ON events(json_extract(payload_json, '$.invocation_id'))
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.invocation.reserved';

CREATE INDEX agent_tool_remote_source_event_lineage
    ON events(json_extract(payload_json, '$.source_brane_id'), sequence)
    WHERE source = 'kernel.agent_tools' AND event_type IN (
        'kernel.agent_tool.remote_source.created', 'kernel.agent_tool.remote_source.updated',
        'kernel.agent_tool.remote_source.disabled', 'kernel.agent_tool.remote_source.deleted'
    );

CREATE INDEX conversation_input_events ON events(sequence)
WHERE source = 'kernel.conversation_inputs';

CREATE INDEX core_history_deletion_exclusions_events ON events (
    json_extract(payload_json, '$.history_id'), sequence
) WHERE event_type='kernel.conversation.deletion_excluded_after_restore.v1';

CREATE INDEX core_history_transition_lookup ON events (
    json_extract(payload_json, '$.restore_id'), sequence
) WHERE event_type = 'kernel.storage.history_transitioned.v1';

CREATE INDEX enrolled_node_event_lookup
    ON events (event_type, json_extract(payload_json, '$.node_id'), sequence);

CREATE INDEX events_authorization_identity_idx
    ON events (json_extract(payload_json, '$.authorization_id'))
    WHERE json_extract(payload_json, '$.authorization_id') IS NOT NULL;

CREATE INDEX events_event_type_idx ON events(event_type);

CREATE INDEX events_job_identity_idx
    ON events (json_extract(payload_json, '$.job_id'))
    WHERE json_extract(payload_json, '$.job_id') IS NOT NULL;

CREATE INDEX events_memory_operation_lineage
    ON events(json_extract(payload_json, '$.operation_id'), event_type, sequence)
    WHERE json_type(payload_json, '$.operation_id') = 'text';

CREATE INDEX events_memory_parent_lineage
    ON events(json_extract(payload_json, '$.parent_operation_id'),
              json_extract(payload_json, '$.capability_name'), event_type, sequence)
    WHERE json_type(payload_json, '$.parent_operation_id') = 'text'
      AND json_type(payload_json, '$.capability_name') = 'text';

CREATE INDEX events_model_invocation_lineage
    ON events(json_extract(payload_json, '$.invocation_id'), event_type, sequence)
    WHERE json_type(payload_json, '$.invocation_id') = 'text';

CREATE INDEX events_model_move_lineage
    ON events(json_extract(payload_json, '$.move_id'), event_type, sequence)
    WHERE json_type(payload_json, '$.move_id') = 'text';

CREATE UNIQUE INDEX events_native_stat_invocation
    ON events(json_extract(payload_json, '$.invocation_id'))
    WHERE event_type = 'kernel.native_stats.recorded' AND source = 'kernel.native_stats';

CREATE INDEX events_operation_authorization_identity_idx
    ON events (json_extract(payload_json, '$.operation_record.authorization_id'))
    WHERE json_extract(payload_json, '$.operation_record.authorization_id') IS NOT NULL;

CREATE INDEX events_registry_source_history_idx
ON events (json_extract(payload_json, '$.source_id'), sequence)
WHERE (
    event_type IN (
        'kernel.plugin_registry_source.created',
        'kernel.plugin_registry_source.replaced',
        'kernel.plugin_registry_source.deleted'
    ) OR source = 'kernel.plugin_registry_sources'
);

CREATE INDEX events_relevance_query_history_idx
ON events (json_extract(payload_json, '$.operation_id'), sequence)
WHERE (event_type = 'kernel.relevance.query_operation.recorded'
       OR source = 'kernel.relevance.query');

CREATE INDEX events_run_identity_idx
    ON events (json_extract(payload_json, '$.run_id'))
    WHERE json_extract(payload_json, '$.run_id') IS NOT NULL;

CREATE INDEX events_source_model_type_sequence
    ON events(json_extract(payload_json, '$.source_model_move_id'), event_type, sequence);

CREATE INDEX events_source_sequence_idx ON events (source, sequence);

CREATE INDEX events_type_invocation_sequence_idx
ON events (
    event_type,
    CASE WHEN json_valid(payload_json)
        THEN json_extract(payload_json, '$.invocation_id') END,
    sequence
);

CREATE INDEX events_type_move_sequence_idx
ON events (
    event_type,
    CASE WHEN json_valid(payload_json)
        THEN json_extract(payload_json, '$.move_id') END,
    sequence
);

CREATE INDEX events_type_parent_operation_sequence_idx
ON events (
    event_type,
    CASE WHEN json_valid(payload_json)
        THEN json_extract(payload_json, '$.parent_operation_id') END,
    sequence
);

CREATE INDEX ix_scheduled_events_occurrence
ON events(json_extract(payload_json, '$.occurrence_id'), sequence)
WHERE source = 'kernel.scheduling' AND event_type = 'kernel.scheduling.occurrence';

CREATE INDEX ix_scheduled_events_schedule
ON events(json_extract(payload_json, '$.schedule_id'), sequence)
WHERE source = 'kernel.scheduling' AND event_type = 'kernel.scheduling.schedule';

CREATE INDEX local_managed_context_event_lookup
    ON events (event_type, json_extract(payload_json, '$.context_id'), sequence);

CREATE INDEX local_managed_context_exact_join_lookup
    ON events (event_type, json_extract(payload_json, '$.local_principal_id'),
               json_extract(payload_json, '$.remote_principal_id'));

CREATE INDEX local_node_context_lookup
    ON events (event_type, json_extract(payload_json, '$.context_id'));

CREATE INDEX local_node_event_lookup
    ON events (event_type, json_extract(payload_json, '$.binding_id'), sequence);

CREATE INDEX notification_canonical_sequence_idx ON events(sequence)
    WHERE source='kernel.notifications';

CREATE INDEX operational_failure_event_history
    ON events(json_extract(payload_json, '$.failure_id'), sequence)
    WHERE source = 'kernel.operational_failures';

CREATE INDEX operational_failure_event_watermark ON events(sequence)
    WHERE source = 'kernel.operational_failures';

CREATE INDEX origin_custody_event_lookup
    ON events (event_type, json_extract(payload_json, '$.custody_id'), sequence);

CREATE INDEX origin_custody_preparation_lookup
    ON events (event_type, json_extract(payload_json, '$.preparation.binding.operation_id'),
               json_extract(payload_json, '$.preparation.binding.attempt_id'));

CREATE INDEX origin_custody_unresolved_lookup
    ON events (event_type, json_extract(payload_json, '$.local_principal_id'),
               json_extract(payload_json, '$.custody_state'));

CREATE INDEX pending_control_fact_identity ON events(event_type, json_extract(payload_json, '$.session_id'), sequence);

CREATE INDEX pending_input_fact_identity ON events(event_type, json_extract(payload_json, '$.input_id'), sequence);

CREATE INDEX prior_attempt_authority_event_lookup
    ON events (event_type, json_extract(payload_json, '$.authority_id'), sequence);

CREATE INDEX remote_channel_record_events_idx
    ON events(source, json_extract(payload_json, '$.record_id'), sequence)
    WHERE source = 'kernel.remote_channels';

CREATE INDEX routing_attempt_event_lineage
ON events(json_extract(payload_json, '$.attempt_id'), sequence)
WHERE source = 'kernel.profile_routing'
AND event_type = 'kernel.profile_routing.attempt.updated';

CREATE INDEX routing_profile_events ON events(source, json_extract(payload_json, '$.profile_id'), sequence)
WHERE source = 'kernel.profile.routing_presets';

CREATE INDEX shell_binding_registered_binding_brane_id_idx ON events (json_extract(payload_json, '$.binding_brane_id'), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_installation_id_idx ON events (json_extract(payload_json, '$.installation_id'), created_at DESC, json_extract(payload_json, '$.binding_id'))
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_registration_grant_id_idx ON events (json_extract(payload_json, '$.registration_grant_id'), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_registration_request_id_idx ON events (json_extract(payload_json, '$.registration_request_id'), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_revoked_revocation_request_id_idx ON events (json_extract(payload_json, '$.revocation_request_id'), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.revoked.v1';

CREATE TRIGGER conversation_relevance_lifecycle_event
AFTER INSERT ON events
WHEN NEW.source = 'kernel.conversation.runtime' AND NEW.event_type IN (
    'kernel.conversation.session.archived', 'kernel.conversation.session.restored',
    'kernel.conversation.session.deleted') BEGIN
    UPDATE conversation_relevance_messages
    SET eligible = (NEW.event_type = 'kernel.conversation.session.restored'),
        changed_event_sequence = NEW.sequence
    WHERE conversation_id = json_extract(NEW.payload_json, '$.session_id');
END;

CREATE TRIGGER conversation_relevance_message_event
AFTER INSERT ON events
WHEN NEW.source = 'kernel.conversation.runtime' AND NEW.event_type IN (
    'kernel.conversation.turn.accepted', 'kernel.conversation.turn.completed') BEGIN
    INSERT INTO conversation_relevance_messages VALUES (
        CASE WHEN NEW.event_type = 'kernel.conversation.turn.accepted'
            THEN json_extract(NEW.payload_json, '$.submitted_message_id')
            ELSE json_extract(NEW.payload_json, '$.output_message_id') END,
        json_extract(NEW.payload_json, '$.conversation_id'),
        json_extract(NEW.payload_json, '$.turn_id'),
        CASE WHEN NEW.event_type = 'kernel.conversation.turn.accepted'
            THEN json_extract(NEW.payload_json, '$.submitted_content_object_id')
            ELSE json_extract(NEW.payload_json, '$.output_content_object_id') END,
        CASE WHEN NEW.event_type = 'kernel.conversation.turn.accepted' THEN 'user' ELSE 'assistant' END,
        COALESCE((SELECT archived = 0 FROM conversation_agent_sessions
            WHERE conversation_id = json_extract(NEW.payload_json, '$.conversation_id')), 1),
        NEW.sequence, NEW.sequence
    );
END;

CREATE TRIGGER events_no_delete
BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only');
END;

CREATE TRIGGER events_no_update
BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only');
END;

CREATE TABLE relation_adjacency (
    anchor_target_type TEXT NOT NULL CHECK (
        anchor_target_type IN (
            'brane',
            'event',
            'job',
            'run',
            'move',
            'object',
            'plugin',
            'capability',
            'policy',
            'device'
        )
    ),
    anchor_target_id TEXT NOT NULL CHECK (
        length(trim(anchor_target_id)) > 0
        AND anchor_target_id = trim(anchor_target_id)
    ),
    relation_type TEXT NOT NULL CHECK (
        length(trim(relation_type)) > 0
        AND relation_type = trim(relation_type)
    ),
    source_event_sequence INTEGER NOT NULL CHECK (source_event_sequence > 0),
    relation_id TEXT NOT NULL CHECK (
        length(trim(relation_id)) > 0
        AND relation_id = trim(relation_id)
    ),
    peer_role TEXT NOT NULL CHECK (length(trim(peer_role)) > 0 AND peer_role = trim(peer_role)),
    peer_target_type TEXT NOT NULL CHECK (
        peer_target_type IN (
            'brane',
            'event',
            'job',
            'run',
            'move',
            'object',
            'plugin',
            'capability',
            'policy',
            'device'
        )
    ),
    peer_target_id TEXT NOT NULL CHECK (
        length(trim(peer_target_id)) > 0
        AND peer_target_id = trim(peer_target_id)
    ),
    relation_created_at TEXT NOT NULL CHECK (
        length(trim(relation_created_at)) > 0
        AND relation_created_at = trim(relation_created_at)
    ),
    source_event_id TEXT NOT NULL CHECK (
        length(trim(source_event_id)) > 0
        AND source_event_id = trim(source_event_id)
    ),
    PRIMARY KEY (
        anchor_target_type,
        anchor_target_id,
        relation_type,
        source_event_sequence,
        relation_id,
        peer_role,
        peer_target_type,
        peer_target_id
    ),
    FOREIGN KEY (relation_id) REFERENCES relations(id) ON DELETE CASCADE,
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX relation_adjacency_anchor_cursor_idx
ON relation_adjacency (
    anchor_target_type,
    anchor_target_id,
    relation_type,
    source_event_sequence,
    relation_id
);

CREATE INDEX relation_adjacency_relation_idx ON relation_adjacency (relation_id);

CREATE TABLE relation_participants (
    relation_id TEXT NOT NULL CHECK (
        length(trim(relation_id)) > 0
        AND relation_id = trim(relation_id)
    ),
    position INTEGER NOT NULL CHECK (position > 0),
    role TEXT NOT NULL CHECK (length(trim(role)) > 0 AND role = trim(role)),
    target_type TEXT NOT NULL CHECK (
        target_type IN (
            'brane',
            'event',
            'job',
            'run',
            'move',
            'object',
            'plugin',
            'capability',
            'policy',
            'device'
        )
    ),
    target_id TEXT NOT NULL CHECK (length(trim(target_id)) > 0 AND target_id = trim(target_id)),
    PRIMARY KEY (relation_id, position),
    UNIQUE (relation_id, target_type, target_id),
    FOREIGN KEY (relation_id) REFERENCES relations(id) ON DELETE CASCADE
);

CREATE INDEX relation_participants_target_idx
ON relation_participants (target_type, target_id, relation_id);

CREATE TRIGGER relation_participants_brane_insert_guard
BEFORE INSERT ON relation_participants
WHEN NEW.target_type = 'brane'
    AND NOT EXISTS (SELECT 1 FROM branes WHERE id = NEW.target_id)
BEGIN
    SELECT RAISE(ABORT, 'brane relation participant target not found');
END;

CREATE TRIGGER relation_participants_brane_update_guard
BEFORE UPDATE OF target_type, target_id ON relation_participants
WHEN NEW.target_type = 'brane'
    AND NOT EXISTS (SELECT 1 FROM branes WHERE id = NEW.target_id)
BEGIN
    SELECT RAISE(ABORT, 'brane relation participant target not found');
END;

CREATE TABLE relations (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0 AND id = trim(id)),
    relation_type TEXT NOT NULL CHECK (
        length(trim(relation_type)) > 0
        AND relation_type = trim(relation_type)
    ),
    source_event_id TEXT NOT NULL CHECK (
        length(trim(source_event_id)) > 0
        AND source_event_id = trim(source_event_id)
    ),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    weight REAL NOT NULL DEFAULT 1.0 CHECK (weight >= 0.0),
    schema_version INTEGER NOT NULL DEFAULT 1 CHECK (schema_version > 0),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX relations_type_created_idx
ON relations (relation_type, created_at);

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

CREATE TRIGGER structured_content_object_no_update BEFORE UPDATE ON structured_content_objects
BEGIN
    SELECT RAISE(ABORT, 'Structured content is immutable');
END;

CREATE TABLE structured_content_references (
    brane_id TEXT NOT NULL REFERENCES branes(id),
    object_id TEXT NOT NULL REFERENCES structured_content_objects(object_id),
    schema_id TEXT NOT NULL CHECK (length(trim(schema_id))>0 AND schema_id=trim(schema_id)),
    PRIMARY KEY (brane_id,object_id)
);

CREATE INDEX structured_content_reference_object ON structured_content_references(object_id);

CREATE TRIGGER structured_content_reference_no_update BEFORE UPDATE ON structured_content_references
BEGIN
    SELECT RAISE(ABORT, 'Structured content reference is immutable');
END;

CREATE TRIGGER structured_content_reference_prune AFTER DELETE ON structured_content_references
BEGIN
    DELETE FROM structured_content_objects WHERE object_id=OLD.object_id
        AND NOT EXISTS (
            SELECT 1 FROM structured_content_references WHERE object_id=OLD.object_id
        );
END;

