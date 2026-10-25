-- Core owns operation custody, never provider-private relevance indexes or results.
CREATE TABLE relevance_query_operations (
    operation_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id) DEFERRABLE INITIALLY DEFERRED,
    operation_nonce VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    operation_kind VARCHAR2(255 CHAR) NOT NULL CHECK (operation_kind IN ('readiness', 'query')),
    runtime_generation VARCHAR2(36 BYTE) NOT NULL,
    route_key_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(route_key_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    operation_route_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(operation_route_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    source_plugin_id VARCHAR2(255 CHAR) NOT NULL CHECK (length(source_plugin_id) BETWEEN 1 AND 255),
    authority_id VARCHAR2(511 CHAR) NOT NULL CHECK (length(authority_id) BETWEEN 3 AND 511),
    caller_plugin_id VARCHAR2(255 CHAR) NOT NULL CHECK (length(caller_plugin_id) BETWEEN 1 AND 255),
    purpose_id VARCHAR2(255 CHAR) NOT NULL CHECK (length(purpose_id) BETWEEN 1 AND 255),
    focus_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(focus_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    authority_scope_digest VARCHAR2(71 BYTE) CHECK (REGEXP_LIKE(authority_scope_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    state VARCHAR2(255 CHAR) NOT NULL CHECK (
        state IN ('prepared', 'in_flight', 'succeeded', 'failed', 'outcome_unknown', 'response_rejected')
    ),
    failure_code VARCHAR2(255 CHAR) CHECK (length(failure_code) BETWEEN 1 AND 255),
    created_at VARCHAR2(24 BYTE) NOT NULL CHECK (length(created_at) > 0),
    updated_at VARCHAR2(24 BYTE) NOT NULL CHECK (length(updated_at) > 0),
    nonce_consumed_at VARCHAR2(24 BYTE) CHECK (length(nonce_consumed_at) > 0),
    terminal_at VARCHAR2(24 BYTE) CHECK (length(terminal_at) > 0),
    focus_session_id VARCHAR2(36 BYTE),
    availability_proven NUMBER(1) DEFAULT 0 NOT NULL CHECK (availability_proven IN (0,1)) ,
    provider_plugin_id VARCHAR2(255 CHAR) CHECK (length(provider_plugin_id) BETWEEN 1 AND 255),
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
    )
,
    CHECK (
        availability_proven=0 OR (state = 'succeeded' AND operation_kind = 'query')
    )
)
/
CREATE UNIQUE INDEX relevance_query_operations_active_route_idx ON relevance_query_operations (
    CASE WHEN state IN ('prepared','in_flight') THEN route_key_digest END
)
/
CREATE INDEX relevance_query_operations_runtime_state_idx ON relevance_query_operations(runtime_generation,state)
/
-- Rebuildable source metadata. Fresh instances have no prior events to backfill.
CREATE TABLE conversation_relevance_messages (
    message_id VARCHAR2(36 BYTE) PRIMARY KEY,
    conversation_id VARCHAR2(36 BYTE) NOT NULL,
    turn_id VARCHAR2(36 BYTE) NOT NULL,
    content_object_id VARCHAR2(64 BYTE) NOT NULL,
    role VARCHAR2(9 BYTE) NOT NULL CHECK (role IN ('user','assistant')),
    eligible NUMBER(1) NOT NULL CHECK (eligible IN (0,1)),
    source_event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    changed_event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence)
)
/
CREATE INDEX conversation_relevance_messages_focus_idx ON conversation_relevance_messages(conversation_id,eligible,message_id)
/
CREATE TABLE conversation_relevance_changes (
    corpus_revision NUMBER(19) PRIMARY KEY CHECK (corpus_revision>0),
    message_id VARCHAR2(36 BYTE) NOT NULL REFERENCES conversation_relevance_messages(message_id),
    source_event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    UNIQUE(message_id,source_event_sequence)
)
/
CREATE INDEX conversation_relevance_changes_message_idx ON conversation_relevance_changes(message_id,corpus_revision DESC)
/
CREATE TRIGGER conversation_relevance_change
AFTER INSERT OR UPDATE OF eligible,changed_event_sequence ON conversation_relevance_messages
FOR EACH ROW
BEGIN
    IF INSERTING OR :NEW.changed_event_sequence<>:OLD.changed_event_sequence THEN
        UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
        IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20024,'Message source writer is unavailable'); END IF;
        INSERT INTO conversation_relevance_changes(corpus_revision,message_id,source_event_sequence)
        SELECT COALESCE(MAX(corpus_revision),0)+1,:NEW.message_id,:NEW.changed_event_sequence
        FROM conversation_relevance_changes;
    END IF;
END;
/
CREATE TRIGGER conversation_relevance_event
FOR INSERT ON events
COMPOUND TRIGGER
    TYPE event_record IS RECORD(event_type VARCHAR2(512), payload CLOB, sequence NUMBER);
    TYPE event_list IS TABLE OF event_record INDEX BY PLS_INTEGER;
    pending event_list;
    event_count PLS_INTEGER:=0;
    AFTER EACH ROW IS
    BEGIN
        IF :NEW.source='kernel.conversation.runtime' AND :NEW.event_type IN (
            'kernel.conversation.turn.accepted','kernel.conversation.turn.completed',
            'kernel.conversation.session.archived','kernel.conversation.session.restored',
            'kernel.conversation.session.deleted') THEN
            event_count:=event_count+1;
            pending(event_count).event_type:=:NEW.event_type;
            pending(event_count).payload:=:NEW.payload_json;
            pending(event_count).sequence:=:NEW.sequence;
        END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS
        kind VARCHAR2(512); payload CLOB; event_sequence NUMBER;
        conversation_id_value VARCHAR2(36); turn_id_value VARCHAR2(36);
        message_id_value VARCHAR2(36); object_id_value VARCHAR2(64);
        role_value VARCHAR2(9); eligible_value NUMBER;
    BEGIN
        FOR item IN 1..event_count LOOP
            kind:=pending(item).event_type; payload:=pending(item).payload;
            event_sequence:=pending(item).sequence;
            IF kind IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.completed') THEN
                SELECT JSON_VALUE(payload,'$.conversation_id.stringOnly()' RETURNING VARCHAR2(36) ERROR ON ERROR),
                       JSON_VALUE(payload,'$.turn_id.stringOnly()' RETURNING VARCHAR2(36) ERROR ON ERROR)
                INTO conversation_id_value,turn_id_value FROM dual;
                IF kind='kernel.conversation.turn.accepted' THEN
                    role_value:='user';
                    SELECT JSON_VALUE(payload,'$.submitted_message_id.stringOnly()' RETURNING VARCHAR2(36) ERROR ON ERROR),
                           JSON_VALUE(payload,'$.submitted_content_object_id.stringOnly()' RETURNING VARCHAR2(64) ERROR ON ERROR)
                    INTO message_id_value,object_id_value FROM dual;
                ELSE
                    role_value:='assistant';
                    SELECT JSON_VALUE(payload,'$.output_message_id.stringOnly()' RETURNING VARCHAR2(36) ERROR ON ERROR),
                           JSON_VALUE(payload,'$.output_content_object_id.stringOnly()' RETURNING VARCHAR2(64) ERROR ON ERROR)
                    INTO message_id_value,object_id_value FROM dual;
                END IF;
                SELECT COALESCE(MAX(1-archived),1) INTO eligible_value FROM conversation_agent_sessions
                WHERE conversation_id=conversation_id_value;
                INSERT INTO conversation_relevance_messages VALUES (
                    message_id_value,conversation_id_value,turn_id_value,object_id_value,
                    role_value,eligible_value,event_sequence,event_sequence);
            ELSE
                -- Malformed/oversized lookalike identities cannot address a
                -- message. They remain canonical input for the owning reader
                -- to validate, rather than breaking an unrelated projection.
                SELECT CASE WHEN JSON_EXISTS(payload,'$?(@.session_id.type() == "string")')
                    THEN JSON_VALUE(payload,'$.session_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) END
                INTO conversation_id_value FROM dual;
                eligible_value:=CASE WHEN kind='kernel.conversation.session.restored' THEN 1 ELSE 0 END;
                FOR target IN (SELECT message_id FROM conversation_relevance_messages
                    WHERE conversation_id=conversation_id_value ORDER BY message_id) LOOP
                    UPDATE conversation_relevance_messages SET eligible=eligible_value,
                        changed_event_sequence=event_sequence WHERE message_id=target.message_id;
                END LOOP;
            END IF;
        END LOOP;
    END AFTER STATEMENT;
END;
/
CREATE TABLE feedback_assessments (
    assessment_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    actor_id VARCHAR2(512 BYTE) NOT NULL,
    context_authority_id VARCHAR2(512 BYTE) NOT NULL,
    context_brane_id VARCHAR2(512 BYTE) NOT NULL,
    kind VARCHAR2(512 BYTE) NOT NULL,
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT)
)
/
CREATE INDEX feedback_assessments_context ON feedback_assessments(actor_id,context_authority_id,context_brane_id,kind,assessment_id)
/
CREATE TABLE feedback_command_receipts (
    command_id VARCHAR2(36 BYTE) PRIMARY KEY,
    event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT)
)
/
-- Mutable domain projections use complete coordinates and verified lookup hashes.
CREATE TABLE plugin_domain_record_current (
    storage_key RAW(32) PRIMARY KEY,
    declaring_plugin_id CLOB NOT NULL,
    record_type_id CLOB NOT NULL,
    record_id VARCHAR2(512 CHAR) NOT NULL REFERENCES branes(id),
    declaration_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(declaration_digest,'^sha256:[0-9a-f]{64}$','c')),
    stable_brane_type CLOB NOT NULL,
    version_brane_type CLOB NOT NULL,
    revision NUMBER(19) NOT NULL CHECK (revision BETWEEN 1 AND 9223372036854775807),
    current_version_brane_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    content_object_id VARCHAR2(64 BYTE) NOT NULL CHECK (REGEXP_LIKE(content_object_id,'^[0-9a-f]{64}$','c')),
    lifecycle_state VARCHAR2(10 BYTE) NOT NULL CHECK (lifecycle_state IN ('active','tombstoned')),
    label CLOB NOT NULL,
    summary CLOB NOT NULL,
    semantic_text CLOB NOT NULL,
    created_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES events(id),
    created_event_sequence NUMBER(19) NOT NULL CHECK (created_event_sequence>0),
    created_event_at CLOB NOT NULL,
    changed_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES events(id),
    changed_event_sequence NUMBER(19) NOT NULL ,
    changed_event_at CLOB NOT NULL
,
    CHECK (changed_event_sequence>=created_event_sequence)
)
/
CREATE INDEX plugin_domain_record_current_order ON plugin_domain_record_current(lifecycle_state,changed_event_sequence DESC,record_id)
/
CREATE TRIGGER domain_record_current_shape
BEFORE INSERT OR UPDATE ON plugin_domain_record_current
FOR EACH ROW
DECLARE
    PROCEDURE require_text(value CLOB) IS
    BEGIN
        IF value IS NULL OR DBMS_LOB.GETLENGTH(value)=0 OR DBMS_LOB.COMPARE(value,TRIM(value))<>0 THEN
            RAISE_APPLICATION_ERROR(-20025,'Domain record text is invalid');
        END IF;
    END;
    PROCEDURE bounded_text(value CLOB,maximum_bytes NUMBER,allow_empty BOOLEAN) IS
        offset_value PLS_INTEGER:=1; byte_count PLS_INTEGER:=0; piece VARCHAR2(16000);
    BEGIN
        IF value IS NULL OR (NOT allow_empty AND DBMS_LOB.GETLENGTH(value)=0) THEN
            RAISE_APPLICATION_ERROR(-20025,'Domain record text is unavailable');
        END IF;
        WHILE offset_value<=DBMS_LOB.GETLENGTH(value) LOOP
            piece:=DBMS_LOB.SUBSTR(value,4000,offset_value);
            byte_count:=byte_count+UTL_RAW.LENGTH(UTL_I18N.STRING_TO_RAW(piece,'AL32UTF8'));
            IF byte_count>maximum_bytes THEN RAISE_APPLICATION_ERROR(-20025,'Domain record text exceeds its bound'); END IF;
            -- CLOB offsets use UCS2 units, unlike VARCHAR2 LENGTH in AL32UTF8.
            offset_value:=offset_value+LENGTH2(piece);
        END LOOP;
    END;
BEGIN
    require_text(:NEW.declaring_plugin_id); require_text(:NEW.record_type_id);
    require_text(:NEW.stable_brane_type); require_text(:NEW.version_brane_type);
    require_text(:NEW.created_event_at); require_text(:NEW.changed_event_at);
    bounded_text(:NEW.label,4096,FALSE); bounded_text(:NEW.summary,4096,TRUE);
    bounded_text(:NEW.semantic_text,2048,TRUE);
END;
/
CREATE TABLE plugin_domain_record_corpus_revision (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    revision NUMBER(19) NOT NULL CHECK (revision BETWEEN 0 AND 9007199254740991),
    latest_event_sequence NUMBER(19) NOT NULL CHECK (latest_event_sequence BETWEEN 0 AND 9007199254740991)
)
/
INSERT INTO plugin_domain_record_corpus_revision(singleton,revision,latest_event_sequence) VALUES (1,0,0)
/
CREATE TABLE plugin_domain_record_corpus_events (
    corpus_revision NUMBER(19) PRIMARY KEY CHECK (corpus_revision BETWEEN 1 AND 9007199254740991),
    source_event_sequence NUMBER(19) NOT NULL UNIQUE REFERENCES events(sequence) CHECK (source_event_sequence BETWEEN 1 AND 9007199254740991)
)
/
CREATE TRIGGER domain_record_corpus_events_guard
BEFORE INSERT OR UPDATE OR DELETE ON plugin_domain_record_corpus_events
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    IF NOT INSERTING THEN RAISE_APPLICATION_ERROR(-20026,'Domain record corpus mappings are immutable'); END IF;
    SELECT COUNT(*) INTO valid FROM events WHERE sequence=:NEW.source_event_sequence AND source='kernel.domain_records';
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20026,'Domain record corpus mapping requires its canonical event'); END IF;
END;
/
-- Core-owned non-bearer Job custody; Memory corpora remain provider-private.
CREATE TABLE memory_revectorization_job_authorizations (
    creation_order NUMBER(19) GENERATED ALWAYS AS IDENTITY UNIQUE,
    job_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES jobs(id),
    provider_id CLOB NOT NULL,
    provider_plugin_id CLOB NOT NULL,
    memory_scope_id CLOB NOT NULL,
    created_at CLOB NOT NULL,
    updated_at CLOB NOT NULL,
    authorization_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(authorization_digest,'^sha256:[0-9a-f]{64}$','c')),
    provider_activated_manifest_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(provider_activated_manifest_digest,'^sha256:[0-9a-f]{64}$','c')),
    provider_runtime_artifact_revision VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(provider_runtime_artifact_revision,'^sha256:[0-9a-f]{64}$','c')),
    memory_scope_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(memory_scope_digest,'^sha256:[0-9a-f]{64}$','c')),
    authority_scope_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(authority_scope_digest,'^sha256:[0-9a-f]{64}$','c')),
    binding_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(binding_digest,'^sha256:[0-9a-f]{64}$','c')),
    last_acquired_at CLOB,
    cancel_requested_at CLOB,
    cutover_reserved_at CLOB,
    invalidated_at CLOB,
    authority_scope_schema_id VARCHAR2(64 BYTE) NOT NULL CHECK (authority_scope_schema_id='memory.revectorize.authority_scope.v1'),
    binding_schema_id VARCHAR2(64 BYTE) NOT NULL CHECK (binding_schema_id='memory.revectorize.binding.v1'),
    authorization_json CLOB NOT NULL CHECK (authorization_json IS JSON STRICT),
    state VARCHAR2(16 BYTE) NOT NULL CHECK (state IN ('active','cancel_requested','cutover_reserved','invalidated')),
    acquisition_generation NUMBER(19) DEFAULT 0 NOT NULL CHECK (acquisition_generation BETWEEN 0 AND 9223372036854775807)
)
/
CREATE INDEX memory_authorizations_state ON memory_revectorization_job_authorizations(state,job_id)
/
CREATE TRIGGER memory_authorization_guard
BEFORE INSERT OR UPDATE OR DELETE ON memory_revectorization_job_authorizations
FOR EACH ROW
DECLARE
    valid NUMBER;
    PROCEDURE require_text(value CLOB) IS
    BEGIN
        IF value IS NULL OR DBMS_LOB.GETLENGTH(value)=0 OR DBMS_LOB.COMPARE(value,TRIM(value))<>0 THEN
            RAISE_APPLICATION_ERROR(-20028,'Memory authorization text is invalid');
        END IF;
    END;
BEGIN
    IF DELETING THEN RAISE_APPLICATION_ERROR(-20028,'Memory authorizations cannot be deleted'); END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((:NEW.acquisition_generation=0 AND :NEW.last_acquired_at IS NULL) OR (:NEW.acquisition_generation>0 AND :NEW.last_acquired_at IS NOT NULL)) AND
        ((:NEW.state='active' AND :NEW.cancel_requested_at IS NULL AND :NEW.cutover_reserved_at IS NULL AND :NEW.invalidated_at IS NULL)
        OR (:NEW.state='cancel_requested' AND :NEW.cancel_requested_at IS NOT NULL AND :NEW.cutover_reserved_at IS NULL AND :NEW.invalidated_at IS NULL)
        OR (:NEW.state='cutover_reserved' AND :NEW.cancel_requested_at IS NULL AND :NEW.cutover_reserved_at IS NOT NULL AND :NEW.invalidated_at IS NULL)
        OR (:NEW.state='invalidated' AND :NEW.invalidated_at IS NOT NULL AND NOT (:NEW.cancel_requested_at IS NOT NULL AND :NEW.cutover_reserved_at IS NOT NULL)));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20028,'Invalid Memory authorization state'); END IF;
    require_text(:NEW.provider_id); require_text(:NEW.provider_plugin_id); require_text(:NEW.memory_scope_id);
    require_text(:NEW.created_at); require_text(:NEW.updated_at);
    IF :NEW.last_acquired_at IS NOT NULL THEN require_text(:NEW.last_acquired_at); END IF;
    IF :NEW.cancel_requested_at IS NOT NULL THEN require_text(:NEW.cancel_requested_at); END IF;
    IF :NEW.cutover_reserved_at IS NOT NULL THEN require_text(:NEW.cutover_reserved_at); END IF;
    IF :NEW.invalidated_at IS NOT NULL THEN require_text(:NEW.invalidated_at); END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        JSON_EXISTS(:NEW.authorization_json, '$?(@.type() == "object")')
        AND JSON_VALUE(:NEW.authorization_json,'$.schema_id.stringOnly()' RETURNING VARCHAR2(64))='memory.revectorize.job_authorization.v1'
        AND JSON_VALUE(:NEW.authorization_json,'$.job_type.stringOnly()' RETURNING VARCHAR2(64))='memory.revectorize.v1'
        AND JSON_VALUE(:NEW.authorization_json,'$.job_id.stringOnly()' RETURNING VARCHAR2(71))=:NEW.job_id
        AND DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json,'$.provider.provider_id.stringOnly()' RETURNING CLOB),:NEW.provider_id)=0
        AND DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json,'$.provider.provider_plugin_id.stringOnly()' RETURNING CLOB),:NEW.provider_plugin_id)=0
        AND JSON_VALUE(:NEW.authorization_json,'$.provider.activated_manifest_digest.stringOnly()' RETURNING VARCHAR2(71))=:NEW.provider_activated_manifest_digest
        AND JSON_VALUE(:NEW.authorization_json,'$.provider.runtime_artifact_revision.stringOnly()' RETURNING VARCHAR2(71))=:NEW.provider_runtime_artifact_revision
        AND DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json,'$.memory_scope.memory_scope_id.stringOnly()' RETURNING CLOB),:NEW.memory_scope_id)=0
        AND JSON_VALUE(:NEW.authorization_json,'$.memory_scope.digest.stringOnly()' RETURNING VARCHAR2(71))=:NEW.memory_scope_digest
        AND JSON_VALUE(:NEW.authorization_json,'$.authority_scope.schema_id.stringOnly()' RETURNING VARCHAR2(71))=:NEW.authority_scope_schema_id
        AND JSON_VALUE(:NEW.authorization_json,'$.authority_scope.digest.stringOnly()' RETURNING VARCHAR2(71))=:NEW.authority_scope_digest
        AND JSON_VALUE(:NEW.authorization_json,'$.binding.schema_id.stringOnly()' RETURNING VARCHAR2(71))=:NEW.binding_schema_id
        AND JSON_VALUE(:NEW.authorization_json,'$.binding.digest.stringOnly()' RETURNING VARCHAR2(71))=:NEW.binding_digest;
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20028,'Memory authorization identity is inconsistent'); END IF;
    IF INSERTING THEN
        IF :NEW.state<>'active' OR :NEW.acquisition_generation<>0
           OR :NEW.last_acquired_at IS NOT NULL OR :NEW.cancel_requested_at IS NOT NULL
           OR :NEW.cutover_reserved_at IS NOT NULL OR :NEW.invalidated_at IS NOT NULL
           OR DBMS_LOB.COMPARE(:NEW.created_at,:NEW.updated_at)<>0 THEN
            RAISE_APPLICATION_ERROR(-20028,'Memory authorization must begin active');
        END IF;
        SELECT COUNT(*) INTO valid FROM jobs WHERE id=:NEW.job_id
          AND DBMS_LOB.COMPARE(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running')
          AND JSON_VALUE(payload_json,'$.schema_id.stringOnly()' RETURNING VARCHAR2(64))='memory.revectorize.job_metadata.v1'
          AND JSON_EQUAL(JSON_QUERY(payload_json,'$.job_type' RETURNING CLOB WITH WRAPPER),JSON_QUERY(:NEW.authorization_json,'$.job_type' RETURNING CLOB WITH WRAPPER))
          AND JSON_EQUAL(JSON_QUERY(payload_json,'$.provider' RETURNING CLOB WITH WRAPPER),JSON_QUERY(:NEW.authorization_json,'$.provider' RETURNING CLOB WITH WRAPPER))
          AND JSON_EQUAL(JSON_QUERY(payload_json,'$.memory_scope' RETURNING CLOB WITH WRAPPER),JSON_QUERY(:NEW.authorization_json,'$.memory_scope' RETURNING CLOB WITH WRAPPER))
          AND JSON_EQUAL(JSON_QUERY(payload_json,'$.target_embedding' RETURNING CLOB WITH WRAPPER),JSON_QUERY(:NEW.authorization_json,'$.target_embedding' RETURNING CLOB WITH WRAPPER))
          AND JSON_EQUAL(JSON_QUERY(payload_json,'$.desired_settings_revision' RETURNING CLOB WITH WRAPPER),JSON_QUERY(:NEW.authorization_json,'$.desired_settings_revision' RETURNING CLOB WITH WRAPPER))
          AND JSON_EQUAL(JSON_QUERY(payload_json,'$.binding' RETURNING CLOB WITH WRAPPER),JSON_QUERY(:NEW.authorization_json,'$.binding' RETURNING CLOB WITH WRAPPER))
          AND JSON_EQUAL(JSON_QUERY(payload_json,'$.authority_scope' RETURNING CLOB WITH WRAPPER),JSON_QUERY(:NEW.authorization_json,'$.authority_scope' RETURNING CLOB WITH WRAPPER));
        IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20028,'Memory authorization Job mismatch'); END IF;
    ELSE
        IF ((:NEW.creation_order IS NOT NULL AND :OLD.creation_order IS NOT NULL AND :NEW.creation_order<>:OLD.creation_order) OR (:NEW.creation_order IS NULL AND :OLD.creation_order IS NOT NULL) OR (:NEW.creation_order IS NOT NULL AND :OLD.creation_order IS NULL))
            OR ((:NEW.job_id IS NOT NULL AND :OLD.job_id IS NOT NULL AND :NEW.job_id<>:OLD.job_id) OR (:NEW.job_id IS NULL AND :OLD.job_id IS NOT NULL) OR (:NEW.job_id IS NOT NULL AND :OLD.job_id IS NULL))
            OR ((:NEW.provider_id IS NOT NULL AND :OLD.provider_id IS NOT NULL AND DBMS_LOB.COMPARE(:NEW.provider_id,:OLD.provider_id)<>0) OR (:NEW.provider_id IS NULL AND :OLD.provider_id IS NOT NULL) OR (:NEW.provider_id IS NOT NULL AND :OLD.provider_id IS NULL))
            OR ((:NEW.provider_plugin_id IS NOT NULL AND :OLD.provider_plugin_id IS NOT NULL AND DBMS_LOB.COMPARE(:NEW.provider_plugin_id,:OLD.provider_plugin_id)<>0) OR (:NEW.provider_plugin_id IS NULL AND :OLD.provider_plugin_id IS NOT NULL) OR (:NEW.provider_plugin_id IS NOT NULL AND :OLD.provider_plugin_id IS NULL))
            OR ((:NEW.memory_scope_id IS NOT NULL AND :OLD.memory_scope_id IS NOT NULL AND DBMS_LOB.COMPARE(:NEW.memory_scope_id,:OLD.memory_scope_id)<>0) OR (:NEW.memory_scope_id IS NULL AND :OLD.memory_scope_id IS NOT NULL) OR (:NEW.memory_scope_id IS NOT NULL AND :OLD.memory_scope_id IS NULL))
            OR ((:NEW.created_at IS NOT NULL AND :OLD.created_at IS NOT NULL AND DBMS_LOB.COMPARE(:NEW.created_at,:OLD.created_at)<>0) OR (:NEW.created_at IS NULL AND :OLD.created_at IS NOT NULL) OR (:NEW.created_at IS NOT NULL AND :OLD.created_at IS NULL))
            OR ((:NEW.authorization_digest IS NOT NULL AND :OLD.authorization_digest IS NOT NULL AND :NEW.authorization_digest<>:OLD.authorization_digest) OR (:NEW.authorization_digest IS NULL AND :OLD.authorization_digest IS NOT NULL) OR (:NEW.authorization_digest IS NOT NULL AND :OLD.authorization_digest IS NULL))
            OR ((:NEW.provider_activated_manifest_digest IS NOT NULL AND :OLD.provider_activated_manifest_digest IS NOT NULL AND :NEW.provider_activated_manifest_digest<>:OLD.provider_activated_manifest_digest) OR (:NEW.provider_activated_manifest_digest IS NULL AND :OLD.provider_activated_manifest_digest IS NOT NULL) OR (:NEW.provider_activated_manifest_digest IS NOT NULL AND :OLD.provider_activated_manifest_digest IS NULL))
            OR ((:NEW.provider_runtime_artifact_revision IS NOT NULL AND :OLD.provider_runtime_artifact_revision IS NOT NULL AND :NEW.provider_runtime_artifact_revision<>:OLD.provider_runtime_artifact_revision) OR (:NEW.provider_runtime_artifact_revision IS NULL AND :OLD.provider_runtime_artifact_revision IS NOT NULL) OR (:NEW.provider_runtime_artifact_revision IS NOT NULL AND :OLD.provider_runtime_artifact_revision IS NULL))
            OR ((:NEW.memory_scope_digest IS NOT NULL AND :OLD.memory_scope_digest IS NOT NULL AND :NEW.memory_scope_digest<>:OLD.memory_scope_digest) OR (:NEW.memory_scope_digest IS NULL AND :OLD.memory_scope_digest IS NOT NULL) OR (:NEW.memory_scope_digest IS NOT NULL AND :OLD.memory_scope_digest IS NULL))
            OR ((:NEW.authority_scope_digest IS NOT NULL AND :OLD.authority_scope_digest IS NOT NULL AND :NEW.authority_scope_digest<>:OLD.authority_scope_digest) OR (:NEW.authority_scope_digest IS NULL AND :OLD.authority_scope_digest IS NOT NULL) OR (:NEW.authority_scope_digest IS NOT NULL AND :OLD.authority_scope_digest IS NULL))
            OR ((:NEW.binding_digest IS NOT NULL AND :OLD.binding_digest IS NOT NULL AND :NEW.binding_digest<>:OLD.binding_digest) OR (:NEW.binding_digest IS NULL AND :OLD.binding_digest IS NOT NULL) OR (:NEW.binding_digest IS NOT NULL AND :OLD.binding_digest IS NULL))
            OR ((:NEW.authority_scope_schema_id IS NOT NULL AND :OLD.authority_scope_schema_id IS NOT NULL AND :NEW.authority_scope_schema_id<>:OLD.authority_scope_schema_id) OR (:NEW.authority_scope_schema_id IS NULL AND :OLD.authority_scope_schema_id IS NOT NULL) OR (:NEW.authority_scope_schema_id IS NOT NULL AND :OLD.authority_scope_schema_id IS NULL))
            OR ((:NEW.binding_schema_id IS NOT NULL AND :OLD.binding_schema_id IS NOT NULL AND :NEW.binding_schema_id<>:OLD.binding_schema_id) OR (:NEW.binding_schema_id IS NULL AND :OLD.binding_schema_id IS NOT NULL) OR (:NEW.binding_schema_id IS NOT NULL AND :OLD.binding_schema_id IS NULL))
            OR ((:NEW.authorization_json IS NOT NULL AND :OLD.authorization_json IS NOT NULL AND DBMS_LOB.COMPARE(:NEW.authorization_json,:OLD.authorization_json)<>0) OR (:NEW.authorization_json IS NULL AND :OLD.authorization_json IS NOT NULL) OR (:NEW.authorization_json IS NOT NULL AND :OLD.authorization_json IS NULL)) THEN
            RAISE_APPLICATION_ERROR(-20028,'Memory authorization identity is immutable');
        END IF;
        IF UPDATING('STATE') THEN
            valid:=0;
            IF :OLD.state='active' AND :NEW.state='cutover_reserved' THEN
                SELECT COUNT(*) INTO valid FROM settings WHERE DBMS_LOB.COMPARE(scope_type,'plugin')=0
                AND DBMS_LOB.COMPARE(scope_id,:OLD.provider_plugin_id)=0
                AND DBMS_LOB.COMPARE(setting_key,'kernel.plugin_settings.document.v1')=0
                AND JSON_EXISTS(value_json,'$?(@.type() == "object" && @.revision.type() == "string")')
                AND DBMS_LOB.COMPARE(JSON_VALUE(value_json,'$.revision.stringOnly()' RETURNING CLOB),
                    JSON_VALUE(:OLD.authorization_json,'$.desired_settings_revision.stringOnly()' RETURNING CLOB))=0;
            END IF;
            IF NOT (:OLD.state='active' AND :NEW.state IN ('cancel_requested','invalidated'))
              AND NOT (:OLD.state IN ('cancel_requested','cutover_reserved') AND :NEW.state='invalidated')
              AND NOT (:OLD.state='active' AND :NEW.state='cutover_reserved' AND valid>0) THEN
                RAISE_APPLICATION_ERROR(-20028,'Invalid Memory authorization transition');
            END IF;
            IF ((:NEW.acquisition_generation IS NOT NULL AND :OLD.acquisition_generation IS NOT NULL AND :NEW.acquisition_generation<>:OLD.acquisition_generation) OR (:NEW.acquisition_generation IS NULL AND :OLD.acquisition_generation IS NOT NULL) OR (:NEW.acquisition_generation IS NOT NULL AND :OLD.acquisition_generation IS NULL)) OR ((:NEW.last_acquired_at IS NOT NULL AND :OLD.last_acquired_at IS NOT NULL AND DBMS_LOB.COMPARE(:NEW.last_acquired_at,:OLD.last_acquired_at)<>0) OR (:NEW.last_acquired_at IS NULL AND :OLD.last_acquired_at IS NOT NULL) OR (:NEW.last_acquired_at IS NOT NULL AND :OLD.last_acquired_at IS NULL)) THEN
                RAISE_APPLICATION_ERROR(-20028,'Memory transition cannot acquire authority');
            END IF;
        END IF;
        IF UPDATING('CANCEL_REQUESTED_AT') OR UPDATING('CUTOVER_RESERVED_AT') OR UPDATING('INVALIDATED_AT') THEN
            IF NOT (:OLD.state='active' AND :NEW.state='cancel_requested' AND :OLD.cancel_requested_at IS NULL
                    AND :NEW.cancel_requested_at IS NOT NULL AND :NEW.cutover_reserved_at IS NULL AND :NEW.invalidated_at IS NULL)
              AND NOT (:OLD.state='active' AND :NEW.state='cutover_reserved' AND :OLD.cutover_reserved_at IS NULL
                    AND :NEW.cutover_reserved_at IS NOT NULL AND :NEW.cancel_requested_at IS NULL AND :NEW.invalidated_at IS NULL)
              AND NOT (:OLD.state IN ('active','cancel_requested','cutover_reserved') AND :NEW.state='invalidated'
                    AND :OLD.invalidated_at IS NULL AND :NEW.invalidated_at IS NOT NULL
                    AND NOT ((:NEW.cancel_requested_at IS NOT NULL AND :OLD.cancel_requested_at IS NOT NULL AND DBMS_LOB.COMPARE(:NEW.cancel_requested_at,:OLD.cancel_requested_at)<>0) OR (:NEW.cancel_requested_at IS NULL AND :OLD.cancel_requested_at IS NOT NULL) OR (:NEW.cancel_requested_at IS NOT NULL AND :OLD.cancel_requested_at IS NULL)) AND NOT ((:NEW.cutover_reserved_at IS NOT NULL AND :OLD.cutover_reserved_at IS NOT NULL AND DBMS_LOB.COMPARE(:NEW.cutover_reserved_at,:OLD.cutover_reserved_at)<>0) OR (:NEW.cutover_reserved_at IS NULL AND :OLD.cutover_reserved_at IS NOT NULL) OR (:NEW.cutover_reserved_at IS NOT NULL AND :OLD.cutover_reserved_at IS NULL))) THEN
                RAISE_APPLICATION_ERROR(-20028,'Invalid Memory authorization timestamps');
            END IF;
        END IF;
        IF UPDATING('ACQUISITION_GENERATION') OR UPDATING('LAST_ACQUIRED_AT') THEN
            SELECT COUNT(*) INTO valid FROM jobs WHERE id=:OLD.job_id
                AND DBMS_LOB.COMPARE(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running');
            IF NOT (:OLD.state<>'invalidated' AND :NEW.state=:OLD.state
                AND :NEW.acquisition_generation=:OLD.acquisition_generation+1 AND :NEW.last_acquired_at IS NOT NULL
                AND NOT ((:NEW.cancel_requested_at IS NOT NULL AND :OLD.cancel_requested_at IS NOT NULL AND DBMS_LOB.COMPARE(:NEW.cancel_requested_at,:OLD.cancel_requested_at)<>0) OR (:NEW.cancel_requested_at IS NULL AND :OLD.cancel_requested_at IS NOT NULL) OR (:NEW.cancel_requested_at IS NOT NULL AND :OLD.cancel_requested_at IS NULL)) AND NOT ((:NEW.cutover_reserved_at IS NOT NULL AND :OLD.cutover_reserved_at IS NOT NULL AND DBMS_LOB.COMPARE(:NEW.cutover_reserved_at,:OLD.cutover_reserved_at)<>0) OR (:NEW.cutover_reserved_at IS NULL AND :OLD.cutover_reserved_at IS NOT NULL) OR (:NEW.cutover_reserved_at IS NOT NULL AND :OLD.cutover_reserved_at IS NULL)) AND NOT ((:NEW.invalidated_at IS NOT NULL AND :OLD.invalidated_at IS NOT NULL AND DBMS_LOB.COMPARE(:NEW.invalidated_at,:OLD.invalidated_at)<>0) OR (:NEW.invalidated_at IS NULL AND :OLD.invalidated_at IS NOT NULL) OR (:NEW.invalidated_at IS NOT NULL AND :OLD.invalidated_at IS NULL)) AND valid=1) THEN
                RAISE_APPLICATION_ERROR(-20028,'Invalid Memory authorization acquisition');
            END IF;
        END IF;
    END IF;
END;
/
CREATE TRIGGER memory_one_live_build
FOR INSERT OR UPDATE OF state ON memory_revectorization_job_authorizations
COMPOUND TRIGGER
    TYPE coordinate IS RECORD(provider CLOB,corpus CLOB);
    TYPE coordinates IS TABLE OF coordinate INDEX BY PLS_INTEGER;
    pending coordinates; item_count PLS_INTEGER:=0;
    BEFORE STATEMENT IS
    BEGIN
        UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
        IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20028,'Memory writer is unavailable'); END IF;
    END BEFORE STATEMENT;
    AFTER EACH ROW IS
    BEGIN
        item_count:=item_count+1;
        pending(item_count).provider:=:NEW.provider_plugin_id;
        pending(item_count).corpus:=:NEW.memory_scope_id;
    END AFTER EACH ROW;
    AFTER STATEMENT IS
        provider_value CLOB; corpus_value CLOB; active_count NUMBER;
    BEGIN
        FOR item IN 1..item_count LOOP
            provider_value:=pending(item).provider; corpus_value:=pending(item).corpus;
            SELECT COUNT(*) INTO active_count FROM memory_revectorization_job_authorizations
                WHERE state<>'invalidated' AND DBMS_LOB.COMPARE(provider_plugin_id,provider_value)=0
                AND DBMS_LOB.COMPARE(memory_scope_id,corpus_value)=0;
            IF active_count>1 THEN RAISE_APPLICATION_ERROR(-20027,'A Memory build is already active'); END IF;
        END LOOP;
    END AFTER STATEMENT;
END;
/
CREATE TRIGGER memory_job_guard
BEFORE INSERT OR UPDATE ON jobs
FOR EACH ROW
DECLARE present NUMBER; invalidated NUMBER;
BEGIN
    IF UPDATING AND NOT (UPDATING('ID') OR UPDATING('JOB_TYPE') OR UPDATING('PAYLOAD_JSON') OR UPDATING('STATE')) THEN RETURN; END IF;
    IF UPDATING THEN
        SELECT COUNT(*) INTO present FROM memory_revectorization_job_authorizations WHERE job_id=:OLD.id;
        IF present>0 AND (:NEW.id<>:OLD.id OR DBMS_LOB.COMPARE(:NEW.job_type,:OLD.job_type)<>0
                OR DBMS_LOB.COMPARE(:NEW.payload_json,:OLD.payload_json)<>0) THEN
            RAISE_APPLICATION_ERROR(-20028,'Authorized Memory Job identity is immutable');
        END IF;
    END IF;
    IF :NEW.state IN ('completed','failed','cancelled') THEN
        IF INSERTING AND DBMS_LOB.COMPARE(:NEW.job_type,'memory.revectorize.v1')=0 THEN
            RAISE_APPLICATION_ERROR(-20028,'Memory Job cannot begin terminal');
        ELSIF UPDATING AND (DBMS_LOB.COMPARE(:OLD.job_type,'memory.revectorize.v1')=0
                OR DBMS_LOB.COMPARE(:NEW.job_type,'memory.revectorize.v1')=0) THEN
            SELECT COUNT(*) INTO invalidated FROM memory_revectorization_job_authorizations WHERE job_id=:OLD.id AND state='invalidated';
            IF invalidated<>1 THEN RAISE_APPLICATION_ERROR(-20028,'Memory authorization must be invalidated first'); END IF;
        END IF;
    END IF;
END;
/
CREATE TRIGGER memory_cutover_settings_guard
BEFORE INSERT OR DELETE OR UPDATE ON settings
FOR EACH ROW
DECLARE reserved_count NUMBER;
BEGIN
    IF UPDATING AND NOT (UPDATING('SCOPE_TYPE') OR UPDATING('SCOPE_ID') OR UPDATING('SETTING_KEY') OR UPDATING('VALUE_JSON')) THEN RETURN; END IF;
    IF UPDATING OR DELETING THEN
        IF DBMS_LOB.COMPARE(:OLD.scope_type,'plugin')=0 AND DBMS_LOB.COMPARE(:OLD.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND DBMS_LOB.COMPARE(provider_plugin_id,:OLD.scope_id)=0;
            IF reserved_count>0 THEN RAISE_APPLICATION_ERROR(-20028,'Memory cutover reserves plugin settings'); END IF;
        END IF;
    END IF;
    IF UPDATING OR INSERTING THEN
        IF DBMS_LOB.COMPARE(:NEW.scope_type,'plugin')=0 AND DBMS_LOB.COMPARE(:NEW.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND DBMS_LOB.COMPARE(provider_plugin_id,:NEW.scope_id)=0;
            IF reserved_count>0 THEN RAISE_APPLICATION_ERROR(-20028,'Memory cutover reserves plugin settings'); END IF;
        END IF;
    END IF;
END;
/
