-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE relevance_query_operations (
    operation_id VARCHAR(36) PRIMARY KEY,
    operation_nonce VARCHAR(36) NOT NULL UNIQUE,
    operation_kind VARCHAR(255) NOT NULL CHECK (operation_kind IN ('readiness', 'query')),
    runtime_generation VARCHAR(36) NOT NULL,
    route_key_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(route_key_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    operation_route_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(operation_route_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    source_plugin_id VARCHAR(255) NOT NULL CHECK (length(source_plugin_id) BETWEEN 1 AND 255),
    authority_id VARCHAR(511) NOT NULL CHECK (length(authority_id) BETWEEN 3 AND 511),
    caller_plugin_id VARCHAR(255) NOT NULL CHECK (length(caller_plugin_id) BETWEEN 1 AND 255),
    purpose_id VARCHAR(255) NOT NULL CHECK (length(purpose_id) BETWEEN 1 AND 255),
    focus_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(focus_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    authority_scope_digest VARCHAR(71) CHECK (REGEXP_LIKE(authority_scope_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    state VARCHAR(255) NOT NULL CHECK (
        state IN ('prepared', 'in_flight', 'succeeded', 'failed', 'outcome_unknown', 'response_rejected')
    ),
    failure_code VARCHAR(255) CHECK (length(failure_code) BETWEEN 1 AND 255),
    created_at VARCHAR(24) NOT NULL CHECK (length(created_at) > 0),
    updated_at VARCHAR(24) NOT NULL CHECK (length(updated_at) > 0),
    nonce_consumed_at VARCHAR(24) CHECK (length(nonce_consumed_at) > 0),
    terminal_at VARCHAR(24) CHECK (length(terminal_at) > 0),
    focus_session_id VARCHAR(36),
    availability_proven TINYINT DEFAULT 0 NOT NULL CHECK (availability_proven IN (0,1)),
    provider_plugin_id VARCHAR(255) CHECK (length(provider_plugin_id) BETWEEN 1 AND 255),
    CHECK (REGEXP_LIKE(operation_id, '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', 'c')),
    CHECK (REGEXP_LIKE(operation_nonce, '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', 'c')),
    CHECK (REGEXP_LIKE(runtime_generation, '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', 'c')),
    CHECK (REGEXP_LIKE(focus_session_id, '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', 'c')),
    CHECK (
        (state = 'prepared' AND nonce_consumed_at IS NULL AND terminal_at IS NULL AND failure_code IS NULL)
        OR (state = 'in_flight' AND authority_scope_digest IS NOT NULL AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NULL AND failure_code IS NULL)
        OR (state = 'succeeded' AND authority_scope_digest IS NOT NULL AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NOT NULL AND failure_code IS NULL)
        OR (state = 'failed' AND nonce_consumed_at IS NULL AND terminal_at IS NOT NULL AND failure_code IS NOT NULL)
        OR (state = 'outcome_unknown' AND authority_scope_digest IS NOT NULL AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NOT NULL AND failure_code IS NOT NULL)
        OR (state = 'response_rejected' AND operation_kind = 'query' AND authority_scope_digest IS NOT NULL
            AND nonce_consumed_at IS NOT NULL AND terminal_at IS NOT NULL AND failure_code IS NOT NULL)
    ),
    CHECK (
        availability_proven=0 OR (state = 'succeeded' AND operation_kind = 'query')
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX relevance_query_operations_active_route_idx ON relevance_query_operations ((CASE WHEN state IN ('prepared','in_flight') THEN route_key_digest END))
/
CREATE INDEX relevance_query_operations_runtime_state_idx ON relevance_query_operations (runtime_generation,
    state)
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE conversation_relevance_messages (
    message_id VARCHAR(36) PRIMARY KEY,
    conversation_id VARCHAR(36) NOT NULL,
    turn_id VARCHAR(36) NOT NULL,
    content_object_id VARCHAR(64) NOT NULL,
    role VARCHAR(9) NOT NULL CHECK (role IN ('user','assistant')),
    eligible TINYINT NOT NULL CHECK (eligible IN (0,1)),
    source_event_sequence BIGINT NOT NULL,
    changed_event_sequence BIGINT NOT NULL,
    FOREIGN KEY (source_event_sequence) REFERENCES events(sequence),
    FOREIGN KEY (changed_event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX conversation_relevance_messages_focus_idx ON conversation_relevance_messages (conversation_id,
    eligible,
    message_id)
/
CREATE TABLE conversation_relevance_changes (
    corpus_revision BIGINT PRIMARY KEY CHECK (corpus_revision>0),
    message_id VARCHAR(36) NOT NULL,
    source_event_sequence BIGINT NOT NULL,
    UNIQUE(message_id,source_event_sequence),
    FOREIGN KEY (message_id) REFERENCES conversation_relevance_messages(message_id),
    FOREIGN KEY (source_event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX conversation_relevance_changes_message_idx ON conversation_relevance_changes (message_id,
    corpus_revision DESC)
/
CREATE TRIGGER conversation_relevance_change_ins AFTER INSERT ON conversation_relevance_messages FOR EACH ROW
BEGIN
    IF TRUE OR NEW.changed_event_sequence<>NEW.changed_event_sequence THEN
        UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
        IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Message source writer is unavailable'; END IF;
        INSERT INTO conversation_relevance_changes(corpus_revision,message_id,source_event_sequence)
        SELECT COALESCE(MAX(corpus_revision),0)+1,NEW.message_id,NEW.changed_event_sequence
        FROM conversation_relevance_changes;
    END IF;
END
/
CREATE TRIGGER conversation_relevance_change_upd AFTER UPDATE ON conversation_relevance_messages FOR EACH ROW
BEGIN
    
IF NOT (NEW.eligible <=> OLD.eligible) OR NOT (NEW.changed_event_sequence <=> OLD.changed_event_sequence) THEN
IF FALSE OR NEW.changed_event_sequence<>OLD.changed_event_sequence THEN
        UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
        IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Message source writer is unavailable'; END IF;
        INSERT INTO conversation_relevance_changes(corpus_revision,message_id,source_event_sequence)
        SELECT COALESCE(MAX(corpus_revision),0)+1,NEW.message_id,NEW.changed_event_sequence
        FROM conversation_relevance_changes;
    END IF;
END IF;
END
/
CREATE TRIGGER conversation_relevance_event AFTER INSERT ON events FOR EACH ROW
BEGIN
    DECLARE conversation_id_value VARCHAR(36);
    DECLARE turn_id_value VARCHAR(36);
    DECLARE message_id_value VARCHAR(36);
    DECLARE object_id_value VARCHAR(64);
    DECLARE role_value VARCHAR(9);
    DECLARE eligible_value TINYINT;
    IF NEW.source='kernel.conversation.runtime' THEN
        IF NEW.event_type IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.completed') THEN
            SET conversation_id_value=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin))<=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.conversation_id')) COLLATE utf8mb4_0900_bin) END;
            SET turn_id_value=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin))<=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) END;
            IF NEW.event_type='kernel.conversation.turn.accepted' THEN
                SET role_value='user';
                SET message_id_value=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json, '$.submitted_message_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.submitted_message_id')) COLLATE utf8mb4_0900_bin))<=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.submitted_message_id')) COLLATE utf8mb4_0900_bin) END;
                SET object_id_value=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json, '$.submitted_content_object_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.submitted_content_object_id')) COLLATE utf8mb4_0900_bin))<=64 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.submitted_content_object_id')) COLLATE utf8mb4_0900_bin) END;
            ELSE
                SET role_value='assistant';
                SET message_id_value=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json, '$.output_message_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.output_message_id')) COLLATE utf8mb4_0900_bin))<=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.output_message_id')) COLLATE utf8mb4_0900_bin) END;
                SET object_id_value=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json, '$.output_content_object_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.output_content_object_id')) COLLATE utf8mb4_0900_bin))<=64 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.output_content_object_id')) COLLATE utf8mb4_0900_bin) END;
            END IF;
            SELECT COALESCE(MAX(1-archived),1) INTO eligible_value FROM conversation_agent_sessions WHERE conversation_id=conversation_id_value;
            INSERT INTO conversation_relevance_messages VALUES(message_id_value,conversation_id_value,turn_id_value,object_id_value,role_value,eligible_value,NEW.sequence,NEW.sequence);
        ELSEIF NEW.event_type IN ('kernel.conversation.session.archived','kernel.conversation.session.restored','kernel.conversation.session.deleted') THEN
            SET conversation_id_value=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin))<=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin) END;
            SET eligible_value=CASE WHEN NEW.event_type='kernel.conversation.session.restored' THEN 1 ELSE 0 END;
            UPDATE conversation_relevance_messages SET eligible=eligible_value,changed_event_sequence=NEW.sequence WHERE conversation_id=conversation_id_value;
        END IF;
    END IF;
END
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE feedback_assessments (
    assessment_id VARCHAR(36) PRIMARY KEY,
    actor_id VARCHAR(512) NOT NULL,
    context_authority_id VARCHAR(512) NOT NULL,
    context_brane_id VARCHAR(512) NOT NULL,
    kind VARCHAR(512) NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>0),
    event_sequence BIGINT NOT NULL,
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    FOREIGN KEY (assessment_id) REFERENCES branes(id),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX feedback_assessments_context ON feedback_assessments (actor_id(64),
    context_authority_id(64),
    context_brane_id(64),
    kind(64),
    assessment_id)
/
CREATE TABLE feedback_command_receipts (
    command_id VARCHAR(36) PRIMARY KEY,
    event_sequence BIGINT NOT NULL,
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE plugin_domain_record_current (
    storage_key BINARY(32) PRIMARY KEY,
    declaring_plugin_id LONGTEXT NOT NULL,
    record_type_id LONGTEXT NOT NULL,
    record_id VARCHAR(512) NOT NULL,
    declaration_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(declaration_digest,'^sha256:[0-9a-f]{64}$','c')),
    stable_brane_type LONGTEXT NOT NULL,
    version_brane_type LONGTEXT NOT NULL,
    revision BIGINT NOT NULL CHECK (revision BETWEEN 1 AND 9223372036854775807),
    current_version_brane_id VARCHAR(512) NOT NULL UNIQUE,
    content_object_id VARCHAR(64) NOT NULL CHECK (REGEXP_LIKE(content_object_id,'^[0-9a-f]{64}$','c')),
    lifecycle_state VARCHAR(10) NOT NULL CHECK (lifecycle_state IN ('active','tombstoned')),
    label LONGTEXT NOT NULL,
    summary LONGTEXT NOT NULL,
    semantic_text LONGTEXT NOT NULL,
    created_event_id VARCHAR(512) NOT NULL,
    created_event_sequence BIGINT NOT NULL CHECK (created_event_sequence>0),
    created_event_at LONGTEXT NOT NULL,
    changed_event_id VARCHAR(512) NOT NULL,
    changed_event_sequence BIGINT NOT NULL,
    changed_event_at LONGTEXT NOT NULL,
    CHECK (changed_event_sequence>=created_event_sequence),
    FOREIGN KEY (record_id) REFERENCES branes(id),
    FOREIGN KEY (current_version_brane_id) REFERENCES branes(id),
    FOREIGN KEY (created_event_id) REFERENCES events(id),
    FOREIGN KEY (changed_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX plugin_domain_record_current_order ON plugin_domain_record_current (lifecycle_state,
    changed_event_sequence DESC,
    record_id)
/
CREATE TRIGGER domain_record_current_shape_ins BEFORE INSERT ON plugin_domain_record_current FOR EACH ROW
BEGIN
    IF (NEW.declaring_plugin_id IS NULL OR CHAR_LENGTH(NEW.declaring_plugin_id)=0 OR STRCMP(NEW.declaring_plugin_id,TRIM(NEW.declaring_plugin_id))<>0)
        OR (NEW.record_type_id IS NULL OR CHAR_LENGTH(NEW.record_type_id)=0 OR STRCMP(NEW.record_type_id,TRIM(NEW.record_type_id))<>0)
        OR (NEW.stable_brane_type IS NULL OR CHAR_LENGTH(NEW.stable_brane_type)=0 OR STRCMP(NEW.stable_brane_type,TRIM(NEW.stable_brane_type))<>0)
        OR (NEW.version_brane_type IS NULL OR CHAR_LENGTH(NEW.version_brane_type)=0 OR STRCMP(NEW.version_brane_type,TRIM(NEW.version_brane_type))<>0)
        OR (NEW.created_event_at IS NULL OR CHAR_LENGTH(NEW.created_event_at)=0 OR STRCMP(NEW.created_event_at,TRIM(NEW.created_event_at))<>0)
        OR (NEW.changed_event_at IS NULL OR CHAR_LENGTH(NEW.changed_event_at)=0 OR STRCMP(NEW.changed_event_at,TRIM(NEW.changed_event_at))<>0)
        OR (NEW.label IS NULL OR OCTET_LENGTH(NEW.label) NOT BETWEEN 1 AND 4096)
        OR (NEW.summary IS NULL OR OCTET_LENGTH(NEW.summary)>4096)
        OR (NEW.semantic_text IS NULL OR OCTET_LENGTH(NEW.semantic_text)>2048) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025,MESSAGE_TEXT='Domain record text is invalid or exceeds its bound';
    END IF;
END
/
CREATE TRIGGER domain_record_current_shape_upd BEFORE UPDATE ON plugin_domain_record_current FOR EACH ROW
BEGIN
    IF (NEW.declaring_plugin_id IS NULL OR CHAR_LENGTH(NEW.declaring_plugin_id)=0 OR STRCMP(NEW.declaring_plugin_id,TRIM(NEW.declaring_plugin_id))<>0)
        OR (NEW.record_type_id IS NULL OR CHAR_LENGTH(NEW.record_type_id)=0 OR STRCMP(NEW.record_type_id,TRIM(NEW.record_type_id))<>0)
        OR (NEW.stable_brane_type IS NULL OR CHAR_LENGTH(NEW.stable_brane_type)=0 OR STRCMP(NEW.stable_brane_type,TRIM(NEW.stable_brane_type))<>0)
        OR (NEW.version_brane_type IS NULL OR CHAR_LENGTH(NEW.version_brane_type)=0 OR STRCMP(NEW.version_brane_type,TRIM(NEW.version_brane_type))<>0)
        OR (NEW.created_event_at IS NULL OR CHAR_LENGTH(NEW.created_event_at)=0 OR STRCMP(NEW.created_event_at,TRIM(NEW.created_event_at))<>0)
        OR (NEW.changed_event_at IS NULL OR CHAR_LENGTH(NEW.changed_event_at)=0 OR STRCMP(NEW.changed_event_at,TRIM(NEW.changed_event_at))<>0)
        OR (NEW.label IS NULL OR OCTET_LENGTH(NEW.label) NOT BETWEEN 1 AND 4096)
        OR (NEW.summary IS NULL OR OCTET_LENGTH(NEW.summary)>4096)
        OR (NEW.semantic_text IS NULL OR OCTET_LENGTH(NEW.semantic_text)>2048) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025,MESSAGE_TEXT='Domain record text is invalid or exceeds its bound';
    END IF;
END
/
CREATE TABLE plugin_domain_record_corpus_revision (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    revision BIGINT NOT NULL CHECK (revision BETWEEN 0 AND 9007199254740991),
    latest_event_sequence BIGINT NOT NULL CHECK (latest_event_sequence BETWEEN 0 AND 9007199254740991)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO plugin_domain_record_corpus_revision(singleton,revision,latest_event_sequence) VALUES (1,0,0)
/
CREATE TABLE plugin_domain_record_corpus_events (
    corpus_revision BIGINT PRIMARY KEY CHECK (corpus_revision BETWEEN 1 AND 9007199254740991),
    source_event_sequence BIGINT NOT NULL UNIQUE CHECK (source_event_sequence BETWEEN 1 AND 9007199254740991),
    FOREIGN KEY (source_event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER domain_record_corpus_events_guard_ins BEFORE INSERT ON plugin_domain_record_corpus_events FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    IF NOT TRUE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Domain record corpus mappings are immutable'; END IF;
    SELECT COUNT(*) INTO valid FROM events WHERE sequence=NEW.source_event_sequence AND source='kernel.domain_records';
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Domain record corpus mapping requires its canonical event'; END IF;
END
/
CREATE TRIGGER domain_record_corpus_events_guard_upd BEFORE UPDATE ON plugin_domain_record_corpus_events FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    IF NOT FALSE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Domain record corpus mappings are immutable'; END IF;
    SELECT COUNT(*) INTO valid FROM events WHERE sequence=NEW.source_event_sequence AND source='kernel.domain_records';
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Domain record corpus mapping requires its canonical event'; END IF;
END
/
CREATE TRIGGER domain_record_corpus_events_guard_del BEFORE DELETE ON plugin_domain_record_corpus_events FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    IF NOT FALSE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Domain record corpus mappings are immutable'; END IF;
    SELECT COUNT(*) INTO valid FROM events WHERE sequence=OLD.source_event_sequence AND source='kernel.domain_records';
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Domain record corpus mapping requires its canonical event'; END IF;
END
/
-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE memory_revectorization_job_authorizations (
    creation_order BIGINT AUTO_INCREMENT UNIQUE,
    job_id VARCHAR(36) PRIMARY KEY,
    provider_id LONGTEXT NOT NULL,
    provider_plugin_id LONGTEXT NOT NULL,
    memory_scope_id LONGTEXT NOT NULL,
    created_at LONGTEXT NOT NULL,
    updated_at LONGTEXT NOT NULL,
    authorization_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(authorization_digest,'^sha256:[0-9a-f]{64}$','c')),
    provider_activated_manifest_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(provider_activated_manifest_digest,'^sha256:[0-9a-f]{64}$','c')),
    provider_runtime_artifact_revision VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(provider_runtime_artifact_revision,'^sha256:[0-9a-f]{64}$','c')),
    memory_scope_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(memory_scope_digest,'^sha256:[0-9a-f]{64}$','c')),
    authority_scope_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(authority_scope_digest,'^sha256:[0-9a-f]{64}$','c')),
    binding_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(binding_digest,'^sha256:[0-9a-f]{64}$','c')),
    last_acquired_at LONGTEXT,
    cancel_requested_at LONGTEXT,
    cutover_reserved_at LONGTEXT,
    invalidated_at LONGTEXT,
    authority_scope_schema_id VARCHAR(64) NOT NULL CHECK (authority_scope_schema_id='memory.revectorize.authority_scope.v1'),
    binding_schema_id VARCHAR(64) NOT NULL CHECK (binding_schema_id='memory.revectorize.binding.v1'),
    authorization_json LONGTEXT NOT NULL CHECK (JSON_VALID(authorization_json)=1),
    state VARCHAR(16) NOT NULL CHECK (state IN ('active','cancel_requested','cutover_reserved','invalidated')),
    acquisition_generation BIGINT DEFAULT 0 NOT NULL CHECK (acquisition_generation BETWEEN 0 AND 9223372036854775807),
    FOREIGN KEY (job_id) REFERENCES jobs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX memory_authorizations_state ON memory_revectorization_job_authorizations (state,
    job_id)
/
CREATE TRIGGER memory_authorization_guard_ins BEFORE INSERT ON memory_revectorization_job_authorizations FOR EACH ROW
BEGIN
DECLARE valid BIGINT;
    IF FALSE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorizations cannot be deleted'; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((NEW.acquisition_generation=0 AND NEW.last_acquired_at IS NULL) OR (NEW.acquisition_generation>0 AND NEW.last_acquired_at IS NOT NULL)) AND
        ((NEW.state='active' AND NEW.cancel_requested_at IS NULL AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
        OR (NEW.state='cancel_requested' AND NEW.cancel_requested_at IS NOT NULL AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
        OR (NEW.state='cutover_reserved' AND NEW.cancel_requested_at IS NULL AND NEW.cutover_reserved_at IS NOT NULL AND NEW.invalidated_at IS NULL)
        OR (NEW.state='invalidated' AND NEW.invalidated_at IS NOT NULL AND NOT (NEW.cancel_requested_at IS NOT NULL AND NEW.cutover_reserved_at IS NOT NULL)));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization state'; END IF;
    IF NEW.provider_id IS NULL OR CHAR_LENGTH(NEW.provider_id)=0 OR STRCMP(NEW.provider_id,TRIM(NEW.provider_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF NEW.provider_plugin_id IS NULL OR CHAR_LENGTH(NEW.provider_plugin_id)=0 OR STRCMP(NEW.provider_plugin_id,TRIM(NEW.provider_plugin_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF NEW.memory_scope_id IS NULL OR CHAR_LENGTH(NEW.memory_scope_id)=0 OR STRCMP(NEW.memory_scope_id,TRIM(NEW.memory_scope_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF;
    IF NEW.created_at IS NULL OR CHAR_LENGTH(NEW.created_at)=0 OR STRCMP(NEW.created_at,TRIM(NEW.created_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF NEW.updated_at IS NULL OR CHAR_LENGTH(NEW.updated_at)=0 OR STRCMP(NEW.updated_at,TRIM(NEW.updated_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF;
    IF NEW.last_acquired_at IS NOT NULL THEN IF NEW.last_acquired_at IS NULL OR CHAR_LENGTH(NEW.last_acquired_at)=0 OR STRCMP(NEW.last_acquired_at,TRIM(NEW.last_acquired_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF NEW.cancel_requested_at IS NOT NULL THEN IF NEW.cancel_requested_at IS NULL OR CHAR_LENGTH(NEW.cancel_requested_at)=0 OR STRCMP(NEW.cancel_requested_at,TRIM(NEW.cancel_requested_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF NEW.cutover_reserved_at IS NOT NULL THEN IF NEW.cutover_reserved_at IS NULL OR CHAR_LENGTH(NEW.cutover_reserved_at)=0 OR STRCMP(NEW.cutover_reserved_at,TRIM(NEW.cutover_reserved_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF NEW.invalidated_at IS NOT NULL THEN IF NEW.invalidated_at IS NULL OR CHAR_LENGTH(NEW.invalidated_at)=0 OR STRCMP(NEW.invalidated_at,TRIM(NEW.invalidated_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object')
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.job_authorization.v1'
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.v1'
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.job_id
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_id)=0
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_plugin_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_plugin_id)=0
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.provider_activated_manifest_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END END)=NEW.provider_runtime_artifact_revision
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.memory_scope_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.memory_scope_id')) COLLATE utf8mb4_0900_bin) END),NEW.memory_scope_id)=0
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.memory_scope_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.authority_scope_schema_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.authority_scope_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.binding_schema_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.binding_digest;
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization identity is inconsistent'; END IF;
    IF TRUE THEN
        IF NEW.state<>'active' OR NEW.acquisition_generation<>0
           OR NEW.last_acquired_at IS NOT NULL OR NEW.cancel_requested_at IS NOT NULL
           OR NEW.cutover_reserved_at IS NOT NULL OR NEW.invalidated_at IS NOT NULL
           OR STRCMP(NEW.created_at,NEW.updated_at)<>0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization must begin active';
        END IF;
        SELECT COUNT(*) INTO valid FROM jobs WHERE id=NEW.job_id
          AND STRCMP(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running')
          AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.job_metadata.v1'
          AND (CAST(JSON_EXTRACT(payload_json, '$.job_type') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.job_type') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.provider') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.provider') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.memory_scope') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.target_embedding') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.target_embedding') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.desired_settings_revision') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.desired_settings_revision') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.binding') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.binding') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.authority_scope') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope') AS JSON));
        IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization Job mismatch'; END IF;
    ELSE
        IF ((NEW.creation_order IS NOT NULL AND NEW.creation_order IS NOT NULL AND NEW.creation_order<>NEW.creation_order) OR (NEW.creation_order IS NULL AND NEW.creation_order IS NOT NULL) OR (NEW.creation_order IS NOT NULL AND NEW.creation_order IS NULL))
            OR ((NEW.job_id IS NOT NULL AND NEW.job_id IS NOT NULL AND NEW.job_id<>NEW.job_id) OR (NEW.job_id IS NULL AND NEW.job_id IS NOT NULL) OR (NEW.job_id IS NOT NULL AND NEW.job_id IS NULL))
            OR ((NEW.provider_id IS NOT NULL AND NEW.provider_id IS NOT NULL AND STRCMP(NEW.provider_id,NEW.provider_id)<>0) OR (NEW.provider_id IS NULL AND NEW.provider_id IS NOT NULL) OR (NEW.provider_id IS NOT NULL AND NEW.provider_id IS NULL))
            OR ((NEW.provider_plugin_id IS NOT NULL AND NEW.provider_plugin_id IS NOT NULL AND STRCMP(NEW.provider_plugin_id,NEW.provider_plugin_id)<>0) OR (NEW.provider_plugin_id IS NULL AND NEW.provider_plugin_id IS NOT NULL) OR (NEW.provider_plugin_id IS NOT NULL AND NEW.provider_plugin_id IS NULL))
            OR ((NEW.memory_scope_id IS NOT NULL AND NEW.memory_scope_id IS NOT NULL AND STRCMP(NEW.memory_scope_id,NEW.memory_scope_id)<>0) OR (NEW.memory_scope_id IS NULL AND NEW.memory_scope_id IS NOT NULL) OR (NEW.memory_scope_id IS NOT NULL AND NEW.memory_scope_id IS NULL))
            OR ((NEW.created_at IS NOT NULL AND NEW.created_at IS NOT NULL AND STRCMP(NEW.created_at,NEW.created_at)<>0) OR (NEW.created_at IS NULL AND NEW.created_at IS NOT NULL) OR (NEW.created_at IS NOT NULL AND NEW.created_at IS NULL))
            OR ((NEW.authorization_digest IS NOT NULL AND NEW.authorization_digest IS NOT NULL AND NEW.authorization_digest<>NEW.authorization_digest) OR (NEW.authorization_digest IS NULL AND NEW.authorization_digest IS NOT NULL) OR (NEW.authorization_digest IS NOT NULL AND NEW.authorization_digest IS NULL))
            OR ((NEW.provider_activated_manifest_digest IS NOT NULL AND NEW.provider_activated_manifest_digest IS NOT NULL AND NEW.provider_activated_manifest_digest<>NEW.provider_activated_manifest_digest) OR (NEW.provider_activated_manifest_digest IS NULL AND NEW.provider_activated_manifest_digest IS NOT NULL) OR (NEW.provider_activated_manifest_digest IS NOT NULL AND NEW.provider_activated_manifest_digest IS NULL))
            OR ((NEW.provider_runtime_artifact_revision IS NOT NULL AND NEW.provider_runtime_artifact_revision IS NOT NULL AND NEW.provider_runtime_artifact_revision<>NEW.provider_runtime_artifact_revision) OR (NEW.provider_runtime_artifact_revision IS NULL AND NEW.provider_runtime_artifact_revision IS NOT NULL) OR (NEW.provider_runtime_artifact_revision IS NOT NULL AND NEW.provider_runtime_artifact_revision IS NULL))
            OR ((NEW.memory_scope_digest IS NOT NULL AND NEW.memory_scope_digest IS NOT NULL AND NEW.memory_scope_digest<>NEW.memory_scope_digest) OR (NEW.memory_scope_digest IS NULL AND NEW.memory_scope_digest IS NOT NULL) OR (NEW.memory_scope_digest IS NOT NULL AND NEW.memory_scope_digest IS NULL))
            OR ((NEW.authority_scope_digest IS NOT NULL AND NEW.authority_scope_digest IS NOT NULL AND NEW.authority_scope_digest<>NEW.authority_scope_digest) OR (NEW.authority_scope_digest IS NULL AND NEW.authority_scope_digest IS NOT NULL) OR (NEW.authority_scope_digest IS NOT NULL AND NEW.authority_scope_digest IS NULL))
            OR ((NEW.binding_digest IS NOT NULL AND NEW.binding_digest IS NOT NULL AND NEW.binding_digest<>NEW.binding_digest) OR (NEW.binding_digest IS NULL AND NEW.binding_digest IS NOT NULL) OR (NEW.binding_digest IS NOT NULL AND NEW.binding_digest IS NULL))
            OR ((NEW.authority_scope_schema_id IS NOT NULL AND NEW.authority_scope_schema_id IS NOT NULL AND NEW.authority_scope_schema_id<>NEW.authority_scope_schema_id) OR (NEW.authority_scope_schema_id IS NULL AND NEW.authority_scope_schema_id IS NOT NULL) OR (NEW.authority_scope_schema_id IS NOT NULL AND NEW.authority_scope_schema_id IS NULL))
            OR ((NEW.binding_schema_id IS NOT NULL AND NEW.binding_schema_id IS NOT NULL AND NEW.binding_schema_id<>NEW.binding_schema_id) OR (NEW.binding_schema_id IS NULL AND NEW.binding_schema_id IS NOT NULL) OR (NEW.binding_schema_id IS NOT NULL AND NEW.binding_schema_id IS NULL))
            OR ((NEW.authorization_json IS NOT NULL AND NEW.authorization_json IS NOT NULL AND STRCMP(NEW.authorization_json,NEW.authorization_json)<>0) OR (NEW.authorization_json IS NULL AND NEW.authorization_json IS NOT NULL) OR (NEW.authorization_json IS NOT NULL AND NEW.authorization_json IS NULL)) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization identity is immutable';
        END IF;
        IF NOT (NEW.state <=> NEW.state) THEN
            SET valid = 0;
            IF NEW.state='active' AND NEW.state='cutover_reserved' THEN
                SELECT COUNT(*) INTO valid FROM settings WHERE STRCMP(scope_type,'plugin')=0
                AND STRCMP(scope_id,NEW.provider_plugin_id)=0
                AND STRCMP(setting_key,'kernel.plugin_settings.document.v1')=0
                AND ((CASE (JSON_TYPE(JSON_EXTRACT(value_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(value_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin)) END)='string')
                AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.desired_settings_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.desired_settings_revision')) COLLATE utf8mb4_0900_bin) END))=0;
            END IF;
            IF NOT (NEW.state='active' AND NEW.state IN ('cancel_requested','invalidated'))
              AND NOT (NEW.state IN ('cancel_requested','cutover_reserved') AND NEW.state='invalidated')
              AND NOT (NEW.state='active' AND NEW.state='cutover_reserved' AND valid>0) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization transition';
            END IF;
            IF ((NEW.acquisition_generation IS NOT NULL AND NEW.acquisition_generation IS NOT NULL AND NEW.acquisition_generation<>NEW.acquisition_generation) OR (NEW.acquisition_generation IS NULL AND NEW.acquisition_generation IS NOT NULL) OR (NEW.acquisition_generation IS NOT NULL AND NEW.acquisition_generation IS NULL)) OR ((NEW.last_acquired_at IS NOT NULL AND NEW.last_acquired_at IS NOT NULL AND STRCMP(NEW.last_acquired_at,NEW.last_acquired_at)<>0) OR (NEW.last_acquired_at IS NULL AND NEW.last_acquired_at IS NOT NULL) OR (NEW.last_acquired_at IS NOT NULL AND NEW.last_acquired_at IS NULL)) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory transition cannot acquire authority';
            END IF;
        END IF;
        IF NOT (NEW.cancel_requested_at <=> NEW.cancel_requested_at) OR NOT (NEW.cutover_reserved_at <=> NEW.cutover_reserved_at) OR NOT (NEW.invalidated_at <=> NEW.invalidated_at) THEN
            IF NOT (NEW.state='active' AND NEW.state='cancel_requested' AND NEW.cancel_requested_at IS NULL
                    AND NEW.cancel_requested_at IS NOT NULL AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
              AND NOT (NEW.state='active' AND NEW.state='cutover_reserved' AND NEW.cutover_reserved_at IS NULL
                    AND NEW.cutover_reserved_at IS NOT NULL AND NEW.cancel_requested_at IS NULL AND NEW.invalidated_at IS NULL)
              AND NOT (NEW.state IN ('active','cancel_requested','cutover_reserved') AND NEW.state='invalidated'
                    AND NEW.invalidated_at IS NULL AND NEW.invalidated_at IS NOT NULL
                    AND NOT ((NEW.cancel_requested_at IS NOT NULL AND NEW.cancel_requested_at IS NOT NULL AND STRCMP(NEW.cancel_requested_at,NEW.cancel_requested_at)<>0) OR (NEW.cancel_requested_at IS NULL AND NEW.cancel_requested_at IS NOT NULL) OR (NEW.cancel_requested_at IS NOT NULL AND NEW.cancel_requested_at IS NULL)) AND NOT ((NEW.cutover_reserved_at IS NOT NULL AND NEW.cutover_reserved_at IS NOT NULL AND STRCMP(NEW.cutover_reserved_at,NEW.cutover_reserved_at)<>0) OR (NEW.cutover_reserved_at IS NULL AND NEW.cutover_reserved_at IS NOT NULL) OR (NEW.cutover_reserved_at IS NOT NULL AND NEW.cutover_reserved_at IS NULL))) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization timestamps';
            END IF;
        END IF;
        IF NOT (NEW.acquisition_generation <=> NEW.acquisition_generation) OR NOT (NEW.last_acquired_at <=> NEW.last_acquired_at) THEN
            SELECT COUNT(*) INTO valid FROM jobs WHERE id=NEW.job_id
                AND STRCMP(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running');
            IF NOT (NEW.state<>'invalidated' AND NEW.state=NEW.state
                AND NEW.acquisition_generation=NEW.acquisition_generation+1 AND NEW.last_acquired_at IS NOT NULL
                AND NOT ((NEW.cancel_requested_at IS NOT NULL AND NEW.cancel_requested_at IS NOT NULL AND STRCMP(NEW.cancel_requested_at,NEW.cancel_requested_at)<>0) OR (NEW.cancel_requested_at IS NULL AND NEW.cancel_requested_at IS NOT NULL) OR (NEW.cancel_requested_at IS NOT NULL AND NEW.cancel_requested_at IS NULL)) AND NOT ((NEW.cutover_reserved_at IS NOT NULL AND NEW.cutover_reserved_at IS NOT NULL AND STRCMP(NEW.cutover_reserved_at,NEW.cutover_reserved_at)<>0) OR (NEW.cutover_reserved_at IS NULL AND NEW.cutover_reserved_at IS NOT NULL) OR (NEW.cutover_reserved_at IS NOT NULL AND NEW.cutover_reserved_at IS NULL)) AND NOT ((NEW.invalidated_at IS NOT NULL AND NEW.invalidated_at IS NOT NULL AND STRCMP(NEW.invalidated_at,NEW.invalidated_at)<>0) OR (NEW.invalidated_at IS NULL AND NEW.invalidated_at IS NOT NULL) OR (NEW.invalidated_at IS NOT NULL AND NEW.invalidated_at IS NULL)) AND valid=1) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization acquisition';
            END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_authorization_guard_upd BEFORE UPDATE ON memory_revectorization_job_authorizations FOR EACH ROW
BEGIN
DECLARE valid BIGINT;
    IF FALSE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorizations cannot be deleted'; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((NEW.acquisition_generation=0 AND NEW.last_acquired_at IS NULL) OR (NEW.acquisition_generation>0 AND NEW.last_acquired_at IS NOT NULL)) AND
        ((NEW.state='active' AND NEW.cancel_requested_at IS NULL AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
        OR (NEW.state='cancel_requested' AND NEW.cancel_requested_at IS NOT NULL AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
        OR (NEW.state='cutover_reserved' AND NEW.cancel_requested_at IS NULL AND NEW.cutover_reserved_at IS NOT NULL AND NEW.invalidated_at IS NULL)
        OR (NEW.state='invalidated' AND NEW.invalidated_at IS NOT NULL AND NOT (NEW.cancel_requested_at IS NOT NULL AND NEW.cutover_reserved_at IS NOT NULL)));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization state'; END IF;
    IF NEW.provider_id IS NULL OR CHAR_LENGTH(NEW.provider_id)=0 OR STRCMP(NEW.provider_id,TRIM(NEW.provider_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF NEW.provider_plugin_id IS NULL OR CHAR_LENGTH(NEW.provider_plugin_id)=0 OR STRCMP(NEW.provider_plugin_id,TRIM(NEW.provider_plugin_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF NEW.memory_scope_id IS NULL OR CHAR_LENGTH(NEW.memory_scope_id)=0 OR STRCMP(NEW.memory_scope_id,TRIM(NEW.memory_scope_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF;
    IF NEW.created_at IS NULL OR CHAR_LENGTH(NEW.created_at)=0 OR STRCMP(NEW.created_at,TRIM(NEW.created_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF NEW.updated_at IS NULL OR CHAR_LENGTH(NEW.updated_at)=0 OR STRCMP(NEW.updated_at,TRIM(NEW.updated_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF;
    IF NEW.last_acquired_at IS NOT NULL THEN IF NEW.last_acquired_at IS NULL OR CHAR_LENGTH(NEW.last_acquired_at)=0 OR STRCMP(NEW.last_acquired_at,TRIM(NEW.last_acquired_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF NEW.cancel_requested_at IS NOT NULL THEN IF NEW.cancel_requested_at IS NULL OR CHAR_LENGTH(NEW.cancel_requested_at)=0 OR STRCMP(NEW.cancel_requested_at,TRIM(NEW.cancel_requested_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF NEW.cutover_reserved_at IS NOT NULL THEN IF NEW.cutover_reserved_at IS NULL OR CHAR_LENGTH(NEW.cutover_reserved_at)=0 OR STRCMP(NEW.cutover_reserved_at,TRIM(NEW.cutover_reserved_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF NEW.invalidated_at IS NOT NULL THEN IF NEW.invalidated_at IS NULL OR CHAR_LENGTH(NEW.invalidated_at)=0 OR STRCMP(NEW.invalidated_at,TRIM(NEW.invalidated_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object')
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.job_authorization.v1'
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.v1'
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.job_id
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_id)=0
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_plugin_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_plugin_id)=0
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.provider_activated_manifest_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END END)=NEW.provider_runtime_artifact_revision
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.memory_scope_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.memory_scope_id')) COLLATE utf8mb4_0900_bin) END),NEW.memory_scope_id)=0
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.memory_scope_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.authority_scope_schema_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.authority_scope_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.binding_schema_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.binding_digest;
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization identity is inconsistent'; END IF;
    IF FALSE THEN
        IF NEW.state<>'active' OR NEW.acquisition_generation<>0
           OR NEW.last_acquired_at IS NOT NULL OR NEW.cancel_requested_at IS NOT NULL
           OR NEW.cutover_reserved_at IS NOT NULL OR NEW.invalidated_at IS NOT NULL
           OR STRCMP(NEW.created_at,NEW.updated_at)<>0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization must begin active';
        END IF;
        SELECT COUNT(*) INTO valid FROM jobs WHERE id=NEW.job_id
          AND STRCMP(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running')
          AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.job_metadata.v1'
          AND (CAST(JSON_EXTRACT(payload_json, '$.job_type') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.job_type') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.provider') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.provider') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.memory_scope') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.target_embedding') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.target_embedding') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.desired_settings_revision') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.desired_settings_revision') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.binding') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.binding') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.authority_scope') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope') AS JSON));
        IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization Job mismatch'; END IF;
    ELSE
        IF ((NEW.creation_order IS NOT NULL AND OLD.creation_order IS NOT NULL AND NEW.creation_order<>OLD.creation_order) OR (NEW.creation_order IS NULL AND OLD.creation_order IS NOT NULL) OR (NEW.creation_order IS NOT NULL AND OLD.creation_order IS NULL))
            OR ((NEW.job_id IS NOT NULL AND OLD.job_id IS NOT NULL AND NEW.job_id<>OLD.job_id) OR (NEW.job_id IS NULL AND OLD.job_id IS NOT NULL) OR (NEW.job_id IS NOT NULL AND OLD.job_id IS NULL))
            OR ((NEW.provider_id IS NOT NULL AND OLD.provider_id IS NOT NULL AND STRCMP(NEW.provider_id,OLD.provider_id)<>0) OR (NEW.provider_id IS NULL AND OLD.provider_id IS NOT NULL) OR (NEW.provider_id IS NOT NULL AND OLD.provider_id IS NULL))
            OR ((NEW.provider_plugin_id IS NOT NULL AND OLD.provider_plugin_id IS NOT NULL AND STRCMP(NEW.provider_plugin_id,OLD.provider_plugin_id)<>0) OR (NEW.provider_plugin_id IS NULL AND OLD.provider_plugin_id IS NOT NULL) OR (NEW.provider_plugin_id IS NOT NULL AND OLD.provider_plugin_id IS NULL))
            OR ((NEW.memory_scope_id IS NOT NULL AND OLD.memory_scope_id IS NOT NULL AND STRCMP(NEW.memory_scope_id,OLD.memory_scope_id)<>0) OR (NEW.memory_scope_id IS NULL AND OLD.memory_scope_id IS NOT NULL) OR (NEW.memory_scope_id IS NOT NULL AND OLD.memory_scope_id IS NULL))
            OR ((NEW.created_at IS NOT NULL AND OLD.created_at IS NOT NULL AND STRCMP(NEW.created_at,OLD.created_at)<>0) OR (NEW.created_at IS NULL AND OLD.created_at IS NOT NULL) OR (NEW.created_at IS NOT NULL AND OLD.created_at IS NULL))
            OR ((NEW.authorization_digest IS NOT NULL AND OLD.authorization_digest IS NOT NULL AND NEW.authorization_digest<>OLD.authorization_digest) OR (NEW.authorization_digest IS NULL AND OLD.authorization_digest IS NOT NULL) OR (NEW.authorization_digest IS NOT NULL AND OLD.authorization_digest IS NULL))
            OR ((NEW.provider_activated_manifest_digest IS NOT NULL AND OLD.provider_activated_manifest_digest IS NOT NULL AND NEW.provider_activated_manifest_digest<>OLD.provider_activated_manifest_digest) OR (NEW.provider_activated_manifest_digest IS NULL AND OLD.provider_activated_manifest_digest IS NOT NULL) OR (NEW.provider_activated_manifest_digest IS NOT NULL AND OLD.provider_activated_manifest_digest IS NULL))
            OR ((NEW.provider_runtime_artifact_revision IS NOT NULL AND OLD.provider_runtime_artifact_revision IS NOT NULL AND NEW.provider_runtime_artifact_revision<>OLD.provider_runtime_artifact_revision) OR (NEW.provider_runtime_artifact_revision IS NULL AND OLD.provider_runtime_artifact_revision IS NOT NULL) OR (NEW.provider_runtime_artifact_revision IS NOT NULL AND OLD.provider_runtime_artifact_revision IS NULL))
            OR ((NEW.memory_scope_digest IS NOT NULL AND OLD.memory_scope_digest IS NOT NULL AND NEW.memory_scope_digest<>OLD.memory_scope_digest) OR (NEW.memory_scope_digest IS NULL AND OLD.memory_scope_digest IS NOT NULL) OR (NEW.memory_scope_digest IS NOT NULL AND OLD.memory_scope_digest IS NULL))
            OR ((NEW.authority_scope_digest IS NOT NULL AND OLD.authority_scope_digest IS NOT NULL AND NEW.authority_scope_digest<>OLD.authority_scope_digest) OR (NEW.authority_scope_digest IS NULL AND OLD.authority_scope_digest IS NOT NULL) OR (NEW.authority_scope_digest IS NOT NULL AND OLD.authority_scope_digest IS NULL))
            OR ((NEW.binding_digest IS NOT NULL AND OLD.binding_digest IS NOT NULL AND NEW.binding_digest<>OLD.binding_digest) OR (NEW.binding_digest IS NULL AND OLD.binding_digest IS NOT NULL) OR (NEW.binding_digest IS NOT NULL AND OLD.binding_digest IS NULL))
            OR ((NEW.authority_scope_schema_id IS NOT NULL AND OLD.authority_scope_schema_id IS NOT NULL AND NEW.authority_scope_schema_id<>OLD.authority_scope_schema_id) OR (NEW.authority_scope_schema_id IS NULL AND OLD.authority_scope_schema_id IS NOT NULL) OR (NEW.authority_scope_schema_id IS NOT NULL AND OLD.authority_scope_schema_id IS NULL))
            OR ((NEW.binding_schema_id IS NOT NULL AND OLD.binding_schema_id IS NOT NULL AND NEW.binding_schema_id<>OLD.binding_schema_id) OR (NEW.binding_schema_id IS NULL AND OLD.binding_schema_id IS NOT NULL) OR (NEW.binding_schema_id IS NOT NULL AND OLD.binding_schema_id IS NULL))
            OR ((NEW.authorization_json IS NOT NULL AND OLD.authorization_json IS NOT NULL AND STRCMP(NEW.authorization_json,OLD.authorization_json)<>0) OR (NEW.authorization_json IS NULL AND OLD.authorization_json IS NOT NULL) OR (NEW.authorization_json IS NOT NULL AND OLD.authorization_json IS NULL)) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization identity is immutable';
        END IF;
        IF NOT (NEW.state <=> OLD.state) THEN
            SET valid = 0;
            IF OLD.state='active' AND NEW.state='cutover_reserved' THEN
                SELECT COUNT(*) INTO valid FROM settings WHERE STRCMP(scope_type,'plugin')=0
                AND STRCMP(scope_id,OLD.provider_plugin_id)=0
                AND STRCMP(setting_key,'kernel.plugin_settings.document.v1')=0
                AND ((CASE (JSON_TYPE(JSON_EXTRACT(value_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(value_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin)) END)='string')
                AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.desired_settings_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.desired_settings_revision')) COLLATE utf8mb4_0900_bin) END))=0;
            END IF;
            IF NOT (OLD.state='active' AND NEW.state IN ('cancel_requested','invalidated'))
              AND NOT (OLD.state IN ('cancel_requested','cutover_reserved') AND NEW.state='invalidated')
              AND NOT (OLD.state='active' AND NEW.state='cutover_reserved' AND valid>0) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization transition';
            END IF;
            IF ((NEW.acquisition_generation IS NOT NULL AND OLD.acquisition_generation IS NOT NULL AND NEW.acquisition_generation<>OLD.acquisition_generation) OR (NEW.acquisition_generation IS NULL AND OLD.acquisition_generation IS NOT NULL) OR (NEW.acquisition_generation IS NOT NULL AND OLD.acquisition_generation IS NULL)) OR ((NEW.last_acquired_at IS NOT NULL AND OLD.last_acquired_at IS NOT NULL AND STRCMP(NEW.last_acquired_at,OLD.last_acquired_at)<>0) OR (NEW.last_acquired_at IS NULL AND OLD.last_acquired_at IS NOT NULL) OR (NEW.last_acquired_at IS NOT NULL AND OLD.last_acquired_at IS NULL)) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory transition cannot acquire authority';
            END IF;
        END IF;
        IF NOT (NEW.cancel_requested_at <=> OLD.cancel_requested_at) OR NOT (NEW.cutover_reserved_at <=> OLD.cutover_reserved_at) OR NOT (NEW.invalidated_at <=> OLD.invalidated_at) THEN
            IF NOT (OLD.state='active' AND NEW.state='cancel_requested' AND OLD.cancel_requested_at IS NULL
                    AND NEW.cancel_requested_at IS NOT NULL AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
              AND NOT (OLD.state='active' AND NEW.state='cutover_reserved' AND OLD.cutover_reserved_at IS NULL
                    AND NEW.cutover_reserved_at IS NOT NULL AND NEW.cancel_requested_at IS NULL AND NEW.invalidated_at IS NULL)
              AND NOT (OLD.state IN ('active','cancel_requested','cutover_reserved') AND NEW.state='invalidated'
                    AND OLD.invalidated_at IS NULL AND NEW.invalidated_at IS NOT NULL
                    AND NOT ((NEW.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NOT NULL AND STRCMP(NEW.cancel_requested_at,OLD.cancel_requested_at)<>0) OR (NEW.cancel_requested_at IS NULL AND OLD.cancel_requested_at IS NOT NULL) OR (NEW.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NULL)) AND NOT ((NEW.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NOT NULL AND STRCMP(NEW.cutover_reserved_at,OLD.cutover_reserved_at)<>0) OR (NEW.cutover_reserved_at IS NULL AND OLD.cutover_reserved_at IS NOT NULL) OR (NEW.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NULL))) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization timestamps';
            END IF;
        END IF;
        IF NOT (NEW.acquisition_generation <=> OLD.acquisition_generation) OR NOT (NEW.last_acquired_at <=> OLD.last_acquired_at) THEN
            SELECT COUNT(*) INTO valid FROM jobs WHERE id=OLD.job_id
                AND STRCMP(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running');
            IF NOT (OLD.state<>'invalidated' AND NEW.state=OLD.state
                AND NEW.acquisition_generation=OLD.acquisition_generation+1 AND NEW.last_acquired_at IS NOT NULL
                AND NOT ((NEW.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NOT NULL AND STRCMP(NEW.cancel_requested_at,OLD.cancel_requested_at)<>0) OR (NEW.cancel_requested_at IS NULL AND OLD.cancel_requested_at IS NOT NULL) OR (NEW.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NULL)) AND NOT ((NEW.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NOT NULL AND STRCMP(NEW.cutover_reserved_at,OLD.cutover_reserved_at)<>0) OR (NEW.cutover_reserved_at IS NULL AND OLD.cutover_reserved_at IS NOT NULL) OR (NEW.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NULL)) AND NOT ((NEW.invalidated_at IS NOT NULL AND OLD.invalidated_at IS NOT NULL AND STRCMP(NEW.invalidated_at,OLD.invalidated_at)<>0) OR (NEW.invalidated_at IS NULL AND OLD.invalidated_at IS NOT NULL) OR (NEW.invalidated_at IS NOT NULL AND OLD.invalidated_at IS NULL)) AND valid=1) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization acquisition';
            END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_authorization_guard_del BEFORE DELETE ON memory_revectorization_job_authorizations FOR EACH ROW
BEGIN
DECLARE valid BIGINT;
    IF TRUE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorizations cannot be deleted'; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((OLD.acquisition_generation=0 AND OLD.last_acquired_at IS NULL) OR (OLD.acquisition_generation>0 AND OLD.last_acquired_at IS NOT NULL)) AND
        ((OLD.state='active' AND OLD.cancel_requested_at IS NULL AND OLD.cutover_reserved_at IS NULL AND OLD.invalidated_at IS NULL)
        OR (OLD.state='cancel_requested' AND OLD.cancel_requested_at IS NOT NULL AND OLD.cutover_reserved_at IS NULL AND OLD.invalidated_at IS NULL)
        OR (OLD.state='cutover_reserved' AND OLD.cancel_requested_at IS NULL AND OLD.cutover_reserved_at IS NOT NULL AND OLD.invalidated_at IS NULL)
        OR (OLD.state='invalidated' AND OLD.invalidated_at IS NOT NULL AND NOT (OLD.cancel_requested_at IS NOT NULL AND OLD.cutover_reserved_at IS NOT NULL)));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization state'; END IF;
    IF OLD.provider_id IS NULL OR CHAR_LENGTH(OLD.provider_id)=0 OR STRCMP(OLD.provider_id,TRIM(OLD.provider_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF OLD.provider_plugin_id IS NULL OR CHAR_LENGTH(OLD.provider_plugin_id)=0 OR STRCMP(OLD.provider_plugin_id,TRIM(OLD.provider_plugin_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF OLD.memory_scope_id IS NULL OR CHAR_LENGTH(OLD.memory_scope_id)=0 OR STRCMP(OLD.memory_scope_id,TRIM(OLD.memory_scope_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF;
    IF OLD.created_at IS NULL OR CHAR_LENGTH(OLD.created_at)=0 OR STRCMP(OLD.created_at,TRIM(OLD.created_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF OLD.updated_at IS NULL OR CHAR_LENGTH(OLD.updated_at)=0 OR STRCMP(OLD.updated_at,TRIM(OLD.updated_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF;
    IF OLD.last_acquired_at IS NOT NULL THEN IF OLD.last_acquired_at IS NULL OR CHAR_LENGTH(OLD.last_acquired_at)=0 OR STRCMP(OLD.last_acquired_at,TRIM(OLD.last_acquired_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF OLD.cancel_requested_at IS NOT NULL THEN IF OLD.cancel_requested_at IS NULL OR CHAR_LENGTH(OLD.cancel_requested_at)=0 OR STRCMP(OLD.cancel_requested_at,TRIM(OLD.cancel_requested_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF OLD.cutover_reserved_at IS NOT NULL THEN IF OLD.cutover_reserved_at IS NULL OR CHAR_LENGTH(OLD.cutover_reserved_at)=0 OR STRCMP(OLD.cutover_reserved_at,TRIM(OLD.cutover_reserved_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF OLD.invalidated_at IS NOT NULL THEN IF OLD.invalidated_at IS NULL OR CHAR_LENGTH(OLD.invalidated_at)=0 OR STRCMP(OLD.invalidated_at,TRIM(OLD.invalidated_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((CASE (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object')
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.job_authorization.v1'
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.v1'
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END END)=OLD.job_id
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.provider.provider_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.provider.provider_id')) COLLATE utf8mb4_0900_bin) END),OLD.provider_id)=0
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.provider.provider_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.provider.provider_plugin_id')) COLLATE utf8mb4_0900_bin) END),OLD.provider_plugin_id)=0
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin) END END)=OLD.provider_activated_manifest_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END END)=OLD.provider_runtime_artifact_revision
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope.memory_scope_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope.memory_scope_id')) COLLATE utf8mb4_0900_bin) END),OLD.memory_scope_id)=0
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin) END END)=OLD.memory_scope_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin) END END)=OLD.authority_scope_schema_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin) END END)=OLD.authority_scope_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin) END END)=OLD.binding_schema_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin) END END)=OLD.binding_digest;
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization identity is inconsistent'; END IF;
    IF FALSE THEN
        IF OLD.state<>'active' OR OLD.acquisition_generation<>0
           OR OLD.last_acquired_at IS NOT NULL OR OLD.cancel_requested_at IS NOT NULL
           OR OLD.cutover_reserved_at IS NOT NULL OR OLD.invalidated_at IS NOT NULL
           OR STRCMP(OLD.created_at,OLD.updated_at)<>0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization must begin active';
        END IF;
        SELECT COUNT(*) INTO valid FROM jobs WHERE id=OLD.job_id
          AND STRCMP(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running')
          AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.job_metadata.v1'
          AND (CAST(JSON_EXTRACT(payload_json, '$.job_type') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.job_type') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.provider') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.provider') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.memory_scope') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.target_embedding') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.target_embedding') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.desired_settings_revision') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.desired_settings_revision') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.binding') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.binding') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.authority_scope') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope') AS JSON));
        IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization Job mismatch'; END IF;
    ELSE
        IF ((OLD.creation_order IS NOT NULL AND OLD.creation_order IS NOT NULL AND OLD.creation_order<>OLD.creation_order) OR (OLD.creation_order IS NULL AND OLD.creation_order IS NOT NULL) OR (OLD.creation_order IS NOT NULL AND OLD.creation_order IS NULL))
            OR ((OLD.job_id IS NOT NULL AND OLD.job_id IS NOT NULL AND OLD.job_id<>OLD.job_id) OR (OLD.job_id IS NULL AND OLD.job_id IS NOT NULL) OR (OLD.job_id IS NOT NULL AND OLD.job_id IS NULL))
            OR ((OLD.provider_id IS NOT NULL AND OLD.provider_id IS NOT NULL AND STRCMP(OLD.provider_id,OLD.provider_id)<>0) OR (OLD.provider_id IS NULL AND OLD.provider_id IS NOT NULL) OR (OLD.provider_id IS NOT NULL AND OLD.provider_id IS NULL))
            OR ((OLD.provider_plugin_id IS NOT NULL AND OLD.provider_plugin_id IS NOT NULL AND STRCMP(OLD.provider_plugin_id,OLD.provider_plugin_id)<>0) OR (OLD.provider_plugin_id IS NULL AND OLD.provider_plugin_id IS NOT NULL) OR (OLD.provider_plugin_id IS NOT NULL AND OLD.provider_plugin_id IS NULL))
            OR ((OLD.memory_scope_id IS NOT NULL AND OLD.memory_scope_id IS NOT NULL AND STRCMP(OLD.memory_scope_id,OLD.memory_scope_id)<>0) OR (OLD.memory_scope_id IS NULL AND OLD.memory_scope_id IS NOT NULL) OR (OLD.memory_scope_id IS NOT NULL AND OLD.memory_scope_id IS NULL))
            OR ((OLD.created_at IS NOT NULL AND OLD.created_at IS NOT NULL AND STRCMP(OLD.created_at,OLD.created_at)<>0) OR (OLD.created_at IS NULL AND OLD.created_at IS NOT NULL) OR (OLD.created_at IS NOT NULL AND OLD.created_at IS NULL))
            OR ((OLD.authorization_digest IS NOT NULL AND OLD.authorization_digest IS NOT NULL AND OLD.authorization_digest<>OLD.authorization_digest) OR (OLD.authorization_digest IS NULL AND OLD.authorization_digest IS NOT NULL) OR (OLD.authorization_digest IS NOT NULL AND OLD.authorization_digest IS NULL))
            OR ((OLD.provider_activated_manifest_digest IS NOT NULL AND OLD.provider_activated_manifest_digest IS NOT NULL AND OLD.provider_activated_manifest_digest<>OLD.provider_activated_manifest_digest) OR (OLD.provider_activated_manifest_digest IS NULL AND OLD.provider_activated_manifest_digest IS NOT NULL) OR (OLD.provider_activated_manifest_digest IS NOT NULL AND OLD.provider_activated_manifest_digest IS NULL))
            OR ((OLD.provider_runtime_artifact_revision IS NOT NULL AND OLD.provider_runtime_artifact_revision IS NOT NULL AND OLD.provider_runtime_artifact_revision<>OLD.provider_runtime_artifact_revision) OR (OLD.provider_runtime_artifact_revision IS NULL AND OLD.provider_runtime_artifact_revision IS NOT NULL) OR (OLD.provider_runtime_artifact_revision IS NOT NULL AND OLD.provider_runtime_artifact_revision IS NULL))
            OR ((OLD.memory_scope_digest IS NOT NULL AND OLD.memory_scope_digest IS NOT NULL AND OLD.memory_scope_digest<>OLD.memory_scope_digest) OR (OLD.memory_scope_digest IS NULL AND OLD.memory_scope_digest IS NOT NULL) OR (OLD.memory_scope_digest IS NOT NULL AND OLD.memory_scope_digest IS NULL))
            OR ((OLD.authority_scope_digest IS NOT NULL AND OLD.authority_scope_digest IS NOT NULL AND OLD.authority_scope_digest<>OLD.authority_scope_digest) OR (OLD.authority_scope_digest IS NULL AND OLD.authority_scope_digest IS NOT NULL) OR (OLD.authority_scope_digest IS NOT NULL AND OLD.authority_scope_digest IS NULL))
            OR ((OLD.binding_digest IS NOT NULL AND OLD.binding_digest IS NOT NULL AND OLD.binding_digest<>OLD.binding_digest) OR (OLD.binding_digest IS NULL AND OLD.binding_digest IS NOT NULL) OR (OLD.binding_digest IS NOT NULL AND OLD.binding_digest IS NULL))
            OR ((OLD.authority_scope_schema_id IS NOT NULL AND OLD.authority_scope_schema_id IS NOT NULL AND OLD.authority_scope_schema_id<>OLD.authority_scope_schema_id) OR (OLD.authority_scope_schema_id IS NULL AND OLD.authority_scope_schema_id IS NOT NULL) OR (OLD.authority_scope_schema_id IS NOT NULL AND OLD.authority_scope_schema_id IS NULL))
            OR ((OLD.binding_schema_id IS NOT NULL AND OLD.binding_schema_id IS NOT NULL AND OLD.binding_schema_id<>OLD.binding_schema_id) OR (OLD.binding_schema_id IS NULL AND OLD.binding_schema_id IS NOT NULL) OR (OLD.binding_schema_id IS NOT NULL AND OLD.binding_schema_id IS NULL))
            OR ((OLD.authorization_json IS NOT NULL AND OLD.authorization_json IS NOT NULL AND STRCMP(OLD.authorization_json,OLD.authorization_json)<>0) OR (OLD.authorization_json IS NULL AND OLD.authorization_json IS NOT NULL) OR (OLD.authorization_json IS NOT NULL AND OLD.authorization_json IS NULL)) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization identity is immutable';
        END IF;
        IF NOT (OLD.state <=> OLD.state) THEN
            SET valid = 0;
            IF OLD.state='active' AND OLD.state='cutover_reserved' THEN
                SELECT COUNT(*) INTO valid FROM settings WHERE STRCMP(scope_type,'plugin')=0
                AND STRCMP(scope_id,OLD.provider_plugin_id)=0
                AND STRCMP(setting_key,'kernel.plugin_settings.document.v1')=0
                AND ((CASE (JSON_TYPE(JSON_EXTRACT(value_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(value_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin)) END)='string')
                AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.desired_settings_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.desired_settings_revision')) COLLATE utf8mb4_0900_bin) END))=0;
            END IF;
            IF NOT (OLD.state='active' AND OLD.state IN ('cancel_requested','invalidated'))
              AND NOT (OLD.state IN ('cancel_requested','cutover_reserved') AND OLD.state='invalidated')
              AND NOT (OLD.state='active' AND OLD.state='cutover_reserved' AND valid>0) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization transition';
            END IF;
            IF ((OLD.acquisition_generation IS NOT NULL AND OLD.acquisition_generation IS NOT NULL AND OLD.acquisition_generation<>OLD.acquisition_generation) OR (OLD.acquisition_generation IS NULL AND OLD.acquisition_generation IS NOT NULL) OR (OLD.acquisition_generation IS NOT NULL AND OLD.acquisition_generation IS NULL)) OR ((OLD.last_acquired_at IS NOT NULL AND OLD.last_acquired_at IS NOT NULL AND STRCMP(OLD.last_acquired_at,OLD.last_acquired_at)<>0) OR (OLD.last_acquired_at IS NULL AND OLD.last_acquired_at IS NOT NULL) OR (OLD.last_acquired_at IS NOT NULL AND OLD.last_acquired_at IS NULL)) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory transition cannot acquire authority';
            END IF;
        END IF;
        IF NOT (OLD.cancel_requested_at <=> OLD.cancel_requested_at) OR NOT (OLD.cutover_reserved_at <=> OLD.cutover_reserved_at) OR NOT (OLD.invalidated_at <=> OLD.invalidated_at) THEN
            IF NOT (OLD.state='active' AND OLD.state='cancel_requested' AND OLD.cancel_requested_at IS NULL
                    AND OLD.cancel_requested_at IS NOT NULL AND OLD.cutover_reserved_at IS NULL AND OLD.invalidated_at IS NULL)
              AND NOT (OLD.state='active' AND OLD.state='cutover_reserved' AND OLD.cutover_reserved_at IS NULL
                    AND OLD.cutover_reserved_at IS NOT NULL AND OLD.cancel_requested_at IS NULL AND OLD.invalidated_at IS NULL)
              AND NOT (OLD.state IN ('active','cancel_requested','cutover_reserved') AND OLD.state='invalidated'
                    AND OLD.invalidated_at IS NULL AND OLD.invalidated_at IS NOT NULL
                    AND NOT ((OLD.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NOT NULL AND STRCMP(OLD.cancel_requested_at,OLD.cancel_requested_at)<>0) OR (OLD.cancel_requested_at IS NULL AND OLD.cancel_requested_at IS NOT NULL) OR (OLD.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NULL)) AND NOT ((OLD.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NOT NULL AND STRCMP(OLD.cutover_reserved_at,OLD.cutover_reserved_at)<>0) OR (OLD.cutover_reserved_at IS NULL AND OLD.cutover_reserved_at IS NOT NULL) OR (OLD.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NULL))) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization timestamps';
            END IF;
        END IF;
        IF NOT (OLD.acquisition_generation <=> OLD.acquisition_generation) OR NOT (OLD.last_acquired_at <=> OLD.last_acquired_at) THEN
            SELECT COUNT(*) INTO valid FROM jobs WHERE id=OLD.job_id
                AND STRCMP(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running');
            IF NOT (OLD.state<>'invalidated' AND OLD.state=OLD.state
                AND OLD.acquisition_generation=OLD.acquisition_generation+1 AND OLD.last_acquired_at IS NOT NULL
                AND NOT ((OLD.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NOT NULL AND STRCMP(OLD.cancel_requested_at,OLD.cancel_requested_at)<>0) OR (OLD.cancel_requested_at IS NULL AND OLD.cancel_requested_at IS NOT NULL) OR (OLD.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NULL)) AND NOT ((OLD.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NOT NULL AND STRCMP(OLD.cutover_reserved_at,OLD.cutover_reserved_at)<>0) OR (OLD.cutover_reserved_at IS NULL AND OLD.cutover_reserved_at IS NOT NULL) OR (OLD.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NULL)) AND NOT ((OLD.invalidated_at IS NOT NULL AND OLD.invalidated_at IS NOT NULL AND STRCMP(OLD.invalidated_at,OLD.invalidated_at)<>0) OR (OLD.invalidated_at IS NULL AND OLD.invalidated_at IS NOT NULL) OR (OLD.invalidated_at IS NOT NULL AND OLD.invalidated_at IS NULL)) AND valid=1) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization acquisition';
            END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_one_live_build_insert BEFORE INSERT ON memory_revectorization_job_authorizations FOR EACH ROW
BEGIN
    DECLARE active_count BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory writer is unavailable'; END IF;
    IF NEW.state<>'invalidated' THEN
        SELECT COUNT(*) INTO active_count FROM memory_revectorization_job_authorizations
        WHERE state<>'invalidated' AND provider_plugin_id=NEW.provider_plugin_id AND memory_scope_id=NEW.memory_scope_id;
        IF active_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20027,MESSAGE_TEXT='A Memory build is already active'; END IF;
    END IF;
END
/
CREATE TRIGGER memory_one_live_build_update BEFORE UPDATE ON memory_revectorization_job_authorizations FOR EACH ROW
BEGIN
    DECLARE active_count BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory writer is unavailable'; END IF;
    IF NEW.state<>'invalidated' THEN
        SELECT COUNT(*) INTO active_count FROM memory_revectorization_job_authorizations
        WHERE state<>'invalidated' AND job_id<>OLD.job_id AND provider_plugin_id=NEW.provider_plugin_id AND memory_scope_id=NEW.memory_scope_id;
        IF active_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20027,MESSAGE_TEXT='A Memory build is already active'; END IF;
    END IF;
END
/
CREATE TRIGGER memory_job_guard_ins BEFORE INSERT ON jobs FOR EACH ROW
guard_block: BEGIN
DECLARE present BIGINT;
DECLARE invalidated BIGINT;

    IF FALSE AND NOT (NOT (NEW.id <=> NEW.id) OR NOT (NEW.job_type <=> NEW.job_type) OR NOT (NEW.payload_json <=> NEW.payload_json) OR NOT (NEW.state <=> NEW.state)) THEN LEAVE guard_block; END IF;
    IF FALSE THEN
        SELECT COUNT(*) INTO present FROM memory_revectorization_job_authorizations WHERE job_id=NEW.id;
        IF present>0 AND (NEW.id<>NEW.id OR STRCMP(NEW.job_type,NEW.job_type)<>0
                OR STRCMP(NEW.payload_json,NEW.payload_json)<>0) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Authorized Memory Job identity is immutable';
        END IF;
    END IF;
    IF NEW.state IN ('completed','failed','cancelled') THEN
        IF TRUE AND STRCMP(NEW.job_type,'memory.revectorize.v1')=0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory Job cannot begin terminal';
        ELSEIF FALSE AND (STRCMP(NEW.job_type,'memory.revectorize.v1')=0
                OR STRCMP(NEW.job_type,'memory.revectorize.v1')=0) THEN
            SELECT COUNT(*) INTO invalidated FROM memory_revectorization_job_authorizations WHERE job_id=NEW.id AND state='invalidated';
            IF invalidated<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization must be invalidated first'; END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_job_guard_upd BEFORE UPDATE ON jobs FOR EACH ROW
guard_block: BEGIN
DECLARE present BIGINT;
DECLARE invalidated BIGINT;

    IF TRUE AND NOT (NOT (NEW.id <=> OLD.id) OR NOT (NEW.job_type <=> OLD.job_type) OR NOT (NEW.payload_json <=> OLD.payload_json) OR NOT (NEW.state <=> OLD.state)) THEN LEAVE guard_block; END IF;
    IF TRUE THEN
        SELECT COUNT(*) INTO present FROM memory_revectorization_job_authorizations WHERE job_id=OLD.id;
        IF present>0 AND (NEW.id<>OLD.id OR STRCMP(NEW.job_type,OLD.job_type)<>0
                OR STRCMP(NEW.payload_json,OLD.payload_json)<>0) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Authorized Memory Job identity is immutable';
        END IF;
    END IF;
    IF NEW.state IN ('completed','failed','cancelled') THEN
        IF FALSE AND STRCMP(NEW.job_type,'memory.revectorize.v1')=0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory Job cannot begin terminal';
        ELSEIF TRUE AND (STRCMP(OLD.job_type,'memory.revectorize.v1')=0
                OR STRCMP(NEW.job_type,'memory.revectorize.v1')=0) THEN
            SELECT COUNT(*) INTO invalidated FROM memory_revectorization_job_authorizations WHERE job_id=OLD.id AND state='invalidated';
            IF invalidated<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization must be invalidated first'; END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_cutover_settings_guard_ins BEFORE INSERT ON settings FOR EACH ROW
guard_block: BEGIN
DECLARE reserved_count BIGINT;

    IF FALSE AND NOT (NOT (NEW.scope_type <=> NEW.scope_type) OR NOT (NEW.scope_id <=> NEW.scope_id) OR NOT (NEW.setting_key <=> NEW.setting_key) OR NOT (NEW.value_json <=> NEW.value_json)) THEN LEAVE guard_block; END IF;
    IF FALSE OR FALSE THEN
        IF STRCMP(NEW.scope_type,'plugin')=0 AND STRCMP(NEW.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND STRCMP(provider_plugin_id,NEW.scope_id)=0;
            IF reserved_count>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory cutover reserves plugin settings'; END IF;
        END IF;
    END IF;
    IF FALSE OR TRUE THEN
        IF STRCMP(NEW.scope_type,'plugin')=0 AND STRCMP(NEW.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND STRCMP(provider_plugin_id,NEW.scope_id)=0;
            IF reserved_count>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory cutover reserves plugin settings'; END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_cutover_settings_guard_upd BEFORE UPDATE ON settings FOR EACH ROW
guard_block: BEGIN
DECLARE reserved_count BIGINT;

    IF TRUE AND NOT (NOT (NEW.scope_type <=> OLD.scope_type) OR NOT (NEW.scope_id <=> OLD.scope_id) OR NOT (NEW.setting_key <=> OLD.setting_key) OR NOT (NEW.value_json <=> OLD.value_json)) THEN LEAVE guard_block; END IF;
    IF TRUE OR FALSE THEN
        IF STRCMP(OLD.scope_type,'plugin')=0 AND STRCMP(OLD.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND STRCMP(provider_plugin_id,OLD.scope_id)=0;
            IF reserved_count>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory cutover reserves plugin settings'; END IF;
        END IF;
    END IF;
    IF TRUE OR FALSE THEN
        IF STRCMP(NEW.scope_type,'plugin')=0 AND STRCMP(NEW.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND STRCMP(provider_plugin_id,NEW.scope_id)=0;
            IF reserved_count>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory cutover reserves plugin settings'; END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_cutover_settings_guard_del BEFORE DELETE ON settings FOR EACH ROW
guard_block: BEGIN
DECLARE reserved_count BIGINT;

    IF FALSE AND NOT (NOT (OLD.scope_type <=> OLD.scope_type) OR NOT (OLD.scope_id <=> OLD.scope_id) OR NOT (OLD.setting_key <=> OLD.setting_key) OR NOT (OLD.value_json <=> OLD.value_json)) THEN LEAVE guard_block; END IF;
    IF FALSE OR TRUE THEN
        IF STRCMP(OLD.scope_type,'plugin')=0 AND STRCMP(OLD.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND STRCMP(provider_plugin_id,OLD.scope_id)=0;
            IF reserved_count>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory cutover reserves plugin settings'; END IF;
        END IF;
    END IF;
    IF FALSE OR FALSE THEN
        IF STRCMP(OLD.scope_type,'plugin')=0 AND STRCMP(OLD.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND STRCMP(provider_plugin_id,OLD.scope_id)=0;
            IF reserved_count>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory cutover reserves plugin settings'; END IF;
        END IF;
    END IF;
END
/
