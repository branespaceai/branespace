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
