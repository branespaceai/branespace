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
