-- Fresh-install baseline: relevance indexes.
-- Definitions preserve the completed private pre-release schema.

CREATE TABLE conversation_relevance_changes (
    corpus_revision INTEGER PRIMARY KEY,
    message_id TEXT NOT NULL REFERENCES conversation_relevance_messages(message_id),
    source_event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    UNIQUE(message_id, source_event_sequence)
);

CREATE INDEX conversation_relevance_changes_message_idx
ON conversation_relevance_changes(message_id, corpus_revision DESC);

CREATE TABLE conversation_relevance_messages (
    message_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    content_object_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    eligible INTEGER NOT NULL CHECK (eligible IN (0, 1)),
    source_event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    changed_event_sequence INTEGER NOT NULL REFERENCES events(sequence)
);

CREATE INDEX conversation_relevance_messages_focus_idx
ON conversation_relevance_messages(conversation_id, eligible, message_id);

CREATE UNIQUE INDEX relevance_message_content_key ON conversation_relevance_messages(message_id,content_object_id);

CREATE TRIGGER conversation_relevance_eligibility_changed
AFTER UPDATE OF eligible, changed_event_sequence ON conversation_relevance_messages
WHEN NEW.changed_event_sequence != OLD.changed_event_sequence BEGIN
    INSERT INTO conversation_relevance_changes(message_id, source_event_sequence)
    VALUES (NEW.message_id, NEW.changed_event_sequence);
END;

CREATE TRIGGER conversation_relevance_message_inserted
AFTER INSERT ON conversation_relevance_messages BEGIN
    INSERT INTO conversation_relevance_changes(message_id, source_event_sequence)
    VALUES (NEW.message_id, NEW.changed_event_sequence);
END;

CREATE TABLE feedback_assessments (
    assessment_id TEXT PRIMARY KEY REFERENCES branes(id),
    actor_id TEXT NOT NULL,
    context_authority_id TEXT NOT NULL,
    context_brane_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json))
);

CREATE INDEX feedback_assessments_context
    ON feedback_assessments(actor_id, context_authority_id, context_brane_id, kind);

CREATE TABLE feedback_command_receipts (
    command_id TEXT PRIMARY KEY,
    event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json))
);

CREATE TABLE relevance_host_projection_abandonments (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id),
    event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    request_digest TEXT NOT NULL,
    provider_receipt_digest TEXT NOT NULL,
    provider_runtime_artifact_digest TEXT NOT NULL
);

CREATE TRIGGER relevance_projection_abandonment_fact_guard
BEFORE INSERT ON relevance_host_projection_abandonments
WHEN NOT EXISTS (
    SELECT 1 FROM events
    JOIN relevance_host_projection_coordination AS coordination
      ON coordination.job_id = NEW.job_id
    WHERE events.id = NEW.event_id
      AND events.event_type = 'kernel.relevance.projection.abandoned'
      AND events.source = 'kernel.relevance.projection_maintenance'
      AND json_extract(events.payload_json, '$.job_id') = NEW.job_id
      AND json_extract(events.payload_json, '$.authorization_digest') = coordination.authorization_digest
      AND json_extract(events.payload_json, '$.operation_id') = coordination.inflight_operation_id
      AND json_extract(events.payload_json, '$.target_generation_digest') = coordination.target_generation_digest
      AND json_extract(events.payload_json, '$.request_digest') = NEW.request_digest
      AND json_extract(events.payload_json, '$.provider_receipt_digest') = NEW.provider_receipt_digest
      AND json_extract(events.payload_json, '$.provider_runtime_artifact_digest') = NEW.provider_runtime_artifact_digest
      AND coordination.lifecycle_state = 'outcome_unknown'
)
BEGIN
    SELECT RAISE(ABORT, 'index abandonment requires the exact canonical fact');
END;

CREATE TRIGGER relevance_projection_abandonment_immutable
BEFORE UPDATE ON relevance_host_projection_abandonments
BEGIN
    SELECT RAISE(ABORT, 'index abandonment is immutable');
END;

CREATE TRIGGER relevance_projection_abandonment_no_delete
BEFORE DELETE ON relevance_host_projection_abandonments
BEGIN
    SELECT RAISE(ABORT, 'index abandonment is retained');
END;

CREATE TABLE relevance_message_lexical_terms (
    job_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    token TEXT NOT NULL,
    term_count INTEGER NOT NULL,
    PRIMARY KEY (job_id,message_id,token),
    FOREIGN KEY (job_id,message_id) REFERENCES relevance_message_vectors(job_id,message_id) ON DELETE CASCADE,
    CHECK (typeof(token)='text' AND length(token)=26 AND substr(token,1,2) IN ('u:','b:') AND substr(token,3) NOT GLOB '*[^0-9a-f]*'),
    CHECK (typeof(term_count)='integer' AND term_count BETWEEN 1 AND 32768)
);

CREATE TRIGGER relevance_lexical_immutable BEFORE UPDATE ON relevance_message_lexical_terms BEGIN SELECT RAISE(ABORT,'Lexical projection facts are immutable'); END;

CREATE TABLE relevance_message_vectors (
    job_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    vector_data BLOB NOT NULL,
    PRIMARY KEY (job_id,message_id),
    FOREIGN KEY (job_id) REFERENCES relevance_vector_generations(job_id),
    FOREIGN KEY (message_id) REFERENCES relevance_vector_message_versions(message_id) ON DELETE CASCADE
);

CREATE INDEX relevance_message_vector_source ON relevance_message_vectors(message_id);

CREATE TRIGGER relevance_vector_dimensions BEFORE INSERT ON relevance_message_vectors
WHEN typeof(NEW.vector_data)<>'blob' OR NOT EXISTS (SELECT 1 FROM relevance_vector_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=NEW.job_id AND length(NEW.vector_data)=s.dimensions*4)
BEGIN SELECT RAISE(ABORT,'Vector dimensions differ'); END;

CREATE TRIGGER relevance_vector_immutable_3 BEFORE UPDATE ON relevance_message_vectors BEGIN SELECT RAISE(ABORT,'Vector projection facts are immutable'); END;

CREATE TABLE relevance_projection_generations (
    job_id TEXT NOT NULL PRIMARY KEY,
    base_job_id TEXT,
    created_operation_id TEXT NOT NULL,
    last_operation_id TEXT NOT NULL,
    state TEXT NOT NULL,
    indexed_through_revision INTEGER NOT NULL,
    inherited_state_materialized INTEGER NOT NULL,
    revision INTEGER NOT NULL,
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
) STRICT;

CREATE TRIGGER relevance_generation_delete_guard BEFORE DELETE ON relevance_projection_generations
BEGIN SELECT RAISE(ABORT,'Projection generation history is retained'); END;

CREATE TRIGGER relevance_generation_update_guard BEFORE UPDATE ON relevance_projection_generations
WHEN (OLD.job_id<>NEW.job_id
    OR COALESCE(OLD.base_job_id,'-')<>COALESCE(NEW.base_job_id,'-')
    OR OLD.created_operation_id<>NEW.created_operation_id
    OR (OLD.state<>'building' AND NOT (OLD.state='ready' AND NEW.state='abandoned'
        AND EXISTS (SELECT 1 FROM relevance_projection_retirements r WHERE r.job_id=OLD.job_id)))
    OR NEW.revision<>OLD.revision+1
    OR NEW.indexed_through_revision<OLD.indexed_through_revision
    OR NEW.inherited_state_materialized<OLD.inherited_state_materialized)
BEGIN SELECT RAISE(ABORT,'Projection generation transition conflicts'); END;

CREATE TABLE relevance_projection_operation_journal (
    operation_id TEXT NOT NULL PRIMARY KEY,
    job_id TEXT NOT NULL,
    operation_digest TEXT NOT NULL UNIQUE,
    operation_kind TEXT NOT NULL,
    opening_acquisition_generation INTEGER NOT NULL,
    opening_checkpoint_revision INTEGER NOT NULL,
    opening_target_revision INTEGER NOT NULL,
    target_corpus_revision INTEGER NOT NULL,
    from_revision INTEGER NOT NULL,
    through_revision INTEGER NOT NULL,
    batch_digest TEXT,
    opened_at TEXT NOT NULL,
    execute_request_digest TEXT,
    recovery_request_digest TEXT,
    state TEXT NOT NULL,
    embedding_was_dispatched INTEGER NOT NULL,
    revision INTEGER NOT NULL,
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
    CHECK (response_payload IS NULL OR (json_valid(response_payload) AND json_type(response_payload)='object' AND length(response_payload)<=65536))
) STRICT;

CREATE TRIGGER relevance_journal_delete_guard BEFORE DELETE ON relevance_projection_operation_journal BEGIN SELECT RAISE(ABORT,'Projection journal history is retained'); END;

CREATE TRIGGER relevance_journal_update_guard BEFORE UPDATE ON relevance_projection_operation_journal WHEN (OLD.operation_id<>NEW.operation_id OR OLD.job_id<>NEW.job_id OR OLD.operation_digest<>NEW.operation_digest OR OLD.operation_kind<>NEW.operation_kind OR OLD.opening_acquisition_generation<>NEW.opening_acquisition_generation OR OLD.opening_checkpoint_revision<>NEW.opening_checkpoint_revision OR OLD.opening_target_revision<>NEW.opening_target_revision OR OLD.target_corpus_revision<>NEW.target_corpus_revision OR OLD.from_revision<>NEW.from_revision OR OLD.through_revision<>NEW.through_revision OR COALESCE(OLD.batch_digest,'-')<>COALESCE(NEW.batch_digest,'-') OR OLD.opened_at<>NEW.opened_at OR COALESCE(OLD.execute_request_digest,'-')<>COALESCE(NEW.execute_request_digest,'-') OR NEW.revision<>OLD.revision+1 OR NOT ((OLD.state='reserved' AND NEW.state IN ('embedding_dispatched','completed','aborted','effect_unresolved')) OR (OLD.state='embedding_dispatched' AND NEW.state IN ('completed','effect_unresolved'))) OR (NEW.state<>'embedding_dispatched' AND NEW.embedding_was_dispatched<>OLD.embedding_was_dispatched)) BEGIN SELECT RAISE(ABORT,'Projection journal transition conflicts'); END;

CREATE TABLE relevance_projection_retirements (
    job_id TEXT NOT NULL PRIMARY KEY,
    request_digest TEXT NOT NULL,
    FOREIGN KEY(job_id) REFERENCES relevance_host_projection_coordination(job_id),
    CHECK(length(request_digest)=71 AND substr(request_digest,1,7)='sha256:' AND substr(request_digest,8) NOT GLOB '*[^0-9a-f]*')
) STRICT;

CREATE TRIGGER relevance_retirement_delete_guard BEFORE DELETE ON relevance_projection_retirements BEGIN SELECT RAISE(ABORT,'Projection retirement history is immutable'); END;

CREATE TRIGGER relevance_retirement_update_guard BEFORE UPDATE ON relevance_projection_retirements BEGIN SELECT RAISE(ABORT,'Projection retirement history is immutable'); END;

CREATE TABLE "relevance_query_operations" (
    operation_id TEXT PRIMARY KEY CHECK (
        length(operation_id) = 36 AND operation_id = lower(operation_id)
    ),
    operation_nonce TEXT NOT NULL UNIQUE CHECK (
        length(operation_nonce) = 36 AND operation_nonce = lower(operation_nonce)
    ),
    operation_kind TEXT NOT NULL CHECK (
        operation_kind IN ('readiness', 'query')
    ),
    runtime_generation TEXT NOT NULL CHECK (
        length(runtime_generation) = 36 AND runtime_generation = lower(runtime_generation)
    ),
    route_key_digest TEXT NOT NULL CHECK (
        length(route_key_digest) = 71 AND substr(route_key_digest, 1, 7) = 'sha256:'
    ),
    operation_route_digest TEXT NOT NULL CHECK (
        length(operation_route_digest) = 71
        AND substr(operation_route_digest, 1, 7) = 'sha256:'
    ),
    source_plugin_id TEXT NOT NULL CHECK (
        length(source_plugin_id) BETWEEN 1 AND 255
    ),
    authority_id TEXT NOT NULL CHECK (
        length(authority_id) BETWEEN 3 AND 511 AND instr(authority_id, '/') > 1
    ),
    caller_plugin_id TEXT NOT NULL CHECK (
        length(caller_plugin_id) BETWEEN 1 AND 255
    ),
    purpose_id TEXT NOT NULL CHECK (length(purpose_id) BETWEEN 1 AND 255),
    focus_digest TEXT NOT NULL CHECK (
        length(focus_digest) = 71 AND substr(focus_digest, 1, 7) = 'sha256:'
    ),
    authority_scope_digest TEXT CHECK (
        authority_scope_digest IS NULL
        OR (
            length(authority_scope_digest) = 71
            AND substr(authority_scope_digest, 1, 7) = 'sha256:'
        )
    ),
    state TEXT NOT NULL CHECK (
        state IN ('prepared', 'in_flight', 'succeeded', 'failed', 'outcome_unknown',
                  'response_rejected')
    ),
    failure_code TEXT CHECK (
        failure_code IS NULL OR length(failure_code) BETWEEN 1 AND 255
    ),
    created_at TEXT NOT NULL CHECK (length(created_at) > 0),
    updated_at TEXT NOT NULL CHECK (length(updated_at) > 0),
    nonce_consumed_at TEXT CHECK (
        nonce_consumed_at IS NULL OR length(nonce_consumed_at) > 0
    ),
    terminal_at TEXT CHECK (terminal_at IS NULL OR length(terminal_at) > 0),
    focus_session_id TEXT CHECK (
        focus_session_id IS NULL OR (
            length(focus_session_id) = 36
            AND focus_session_id = lower(focus_session_id)
            AND substr(focus_session_id, 9, 1) = '-'
            AND substr(focus_session_id, 14, 1) = '-'
            AND substr(focus_session_id, 19, 1) = '-'
            AND substr(focus_session_id, 24, 1) = '-'
            AND length(replace(focus_session_id, '-', '')) = 32
            AND replace(focus_session_id, '-', '') NOT GLOB '*[^0-9a-f]*'
            AND substr(focus_session_id, 15, 1) = '4'
            AND substr(focus_session_id, 20, 1) IN ('8','9','a','b')
        )
    ),
    availability_proven INTEGER NOT NULL DEFAULT 0 CHECK (
        availability_proven IN (0,1)
        AND (availability_proven = 0 OR (state = 'succeeded' AND operation_kind = 'query'))
    ), provider_plugin_id TEXT CHECK (
    provider_plugin_id IS NULL OR length(provider_plugin_id) BETWEEN 1 AND 255
),
    CHECK (
        (state = 'prepared'
            AND nonce_consumed_at IS NULL
            AND terminal_at IS NULL
            AND failure_code IS NULL)
        OR
        (state = 'in_flight'
            AND authority_scope_digest IS NOT NULL
            AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NULL
            AND failure_code IS NULL)
        OR
        (state = 'succeeded'
            AND authority_scope_digest IS NOT NULL
            AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NOT NULL
            AND failure_code IS NULL)
        OR
        (state = 'failed'
            AND nonce_consumed_at IS NULL
            AND terminal_at IS NOT NULL
            AND failure_code IS NOT NULL)
        OR
        (state = 'outcome_unknown'
            AND authority_scope_digest IS NOT NULL
            AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NOT NULL
            AND failure_code IS NOT NULL)
        OR
        (state = 'response_rejected'
            AND operation_kind = 'query'
            AND authority_scope_digest IS NOT NULL
            AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NOT NULL
            AND failure_code IS NOT NULL)
    )
);

CREATE UNIQUE INDEX relevance_query_operations_active_route_idx
ON relevance_query_operations (route_key_digest)
WHERE state IN ('prepared', 'in_flight');

CREATE INDEX relevance_query_operations_runtime_state_idx
ON relevance_query_operations (runtime_generation, state);

CREATE TABLE relevance_record_lexical_terms (
    job_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    facet_digest TEXT NOT NULL,
    token TEXT NOT NULL,
    term_count INTEGER NOT NULL,
    PRIMARY KEY(job_id,version_id,facet_digest,token),
    FOREIGN KEY(job_id,version_id,facet_digest) REFERENCES relevance_record_vectors(job_id,version_id,facet_digest) ON DELETE CASCADE,
    CHECK(typeof(token)='text' AND length(token)=26 AND substr(token,1,2) IN ('u:','b:') AND substr(token,3) NOT GLOB '*[^0-9a-f]*'),
    CHECK(term_count BETWEEN 1 AND 32768)
) STRICT;

CREATE TRIGGER relevance_record_immutable_4 BEFORE UPDATE ON relevance_record_lexical_terms BEGIN SELECT RAISE(ABORT,'Record vector facts are immutable'); END;

CREATE TABLE relevance_record_vectors (
    job_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    facet_digest TEXT NOT NULL,
    vector_data BLOB NOT NULL,
    PRIMARY KEY(job_id,version_id,facet_digest),
    FOREIGN KEY(job_id,facet_digest) REFERENCES relevance_vector_generation_facets(job_id,facet_digest),
    FOREIGN KEY(version_id) REFERENCES relevance_vector_record_versions(version_id) ON DELETE CASCADE
) STRICT;

CREATE INDEX relevance_record_vector_source ON relevance_record_vectors(version_id);

CREATE TRIGGER relevance_record_dimensions BEFORE INSERT ON relevance_record_vectors WHEN typeof(NEW.vector_data)<>'blob' OR NOT EXISTS (SELECT 1 FROM relevance_vector_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=NEW.job_id AND length(NEW.vector_data)=s.dimensions*4) BEGIN SELECT RAISE(ABORT,'Vector dimensions differ'); END;

CREATE TRIGGER relevance_record_immutable_3 BEFORE UPDATE ON relevance_record_vectors BEGIN SELECT RAISE(ABORT,'Record vector facts are immutable'); END;

CREATE TABLE relevance_vector_facets (
    facet_digest TEXT PRIMARY KEY NOT NULL,
    source_plugin_id TEXT NOT NULL,
    facet_id TEXT NOT NULL,
    CHECK(length(facet_digest)=71 AND substr(facet_digest,1,7)='sha256:' AND substr(facet_digest,8) NOT GLOB '*[^0-9a-f]*')
) STRICT;

CREATE TRIGGER relevance_record_immutable_0 BEFORE UPDATE ON relevance_vector_facets BEGIN SELECT RAISE(ABORT,'Record vector facts are immutable'); END;

CREATE TABLE relevance_vector_generation_facets (
    job_id TEXT NOT NULL,
    facet_digest TEXT NOT NULL,
    PRIMARY KEY(job_id,facet_digest),
    FOREIGN KEY(job_id) REFERENCES relevance_vector_generations(job_id),
    FOREIGN KEY(facet_digest) REFERENCES relevance_vector_facets(facet_digest)
) STRICT;

CREATE TRIGGER relevance_record_immutable_1 BEFORE UPDATE ON relevance_vector_generation_facets BEGIN SELECT RAISE(ABORT,'Record vector facts are immutable'); END;

CREATE TABLE relevance_vector_generations (
    job_id TEXT PRIMARY KEY NOT NULL,
    space_digest TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY (space_digest) REFERENCES relevance_vector_spaces(space_digest)
);

CREATE TRIGGER relevance_vector_immutable_1 BEFORE UPDATE ON relevance_vector_generations BEGIN SELECT RAISE(ABORT,'Vector projection facts are immutable'); END;

CREATE TABLE relevance_vector_message_versions (
    message_id TEXT PRIMARY KEY NOT NULL,
    content_object_id TEXT NOT NULL,
    FOREIGN KEY (message_id,content_object_id) REFERENCES conversation_relevance_messages(message_id,content_object_id),
    FOREIGN KEY (message_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE
);

CREATE TRIGGER relevance_vector_immutable_2 BEFORE UPDATE ON relevance_vector_message_versions BEGIN SELECT RAISE(ABORT,'Vector projection facts are immutable'); END;

CREATE TABLE relevance_vector_record_versions (
    version_id TEXT PRIMARY KEY NOT NULL,
    record_id TEXT NOT NULL,
    content_object_id TEXT NOT NULL,
    FOREIGN KEY(record_id) REFERENCES branes(id),
    FOREIGN KEY(version_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE,
    CHECK(version_id<>record_id)
) STRICT;

CREATE TRIGGER relevance_record_immutable_2 BEFORE UPDATE ON relevance_vector_record_versions BEGIN SELECT RAISE(ABORT,'Record vector facts are immutable'); END;

CREATE TABLE relevance_vector_spaces (
    space_digest TEXT PRIMARY KEY NOT NULL,
    provider_id TEXT NOT NULL,
    provider_plugin_id TEXT NOT NULL,
    provider_artifact_digest TEXT NOT NULL,
    model_id TEXT NOT NULL,
    revision_kind TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    dimensions INTEGER NOT NULL,
    query_preprocessing_id TEXT NOT NULL,
    document_preprocessing_id TEXT NOT NULL,
    normalization TEXT NOT NULL,
    CHECK (dimensions BETWEEN 1 AND 8192),
    CHECK (revision_kind IN ('immutable','provider_managed')),
    CHECK (normalization IN ('none','unit_l2'))
);

CREATE TRIGGER relevance_vector_immutable_0 BEFORE UPDATE ON relevance_vector_spaces BEGIN SELECT RAISE(ABORT,'Vector projection facts are immutable'); END;

