-- Derived eligible-message cardinality; canonical events and corpus revisions are unchanged.
CREATE TABLE conversation_relevance_state (
    singleton INTEGER PRIMARY KEY CHECK (typeof(singleton)='integer' AND singleton=1),
    eligible_count INTEGER NOT NULL CHECK (typeof(eligible_count)='integer' AND eligible_count BETWEEN 0 AND 9223372036854775807),
    projection_revision INTEGER NOT NULL CHECK (typeof(projection_revision)='integer' AND projection_revision BETWEEN 0 AND 9223372036854775807)
);
INSERT INTO conversation_relevance_state
SELECT 1, COUNT(*), 0 FROM conversation_relevance_messages WHERE eligible=1;
CREATE TRIGGER message_source_state_insert AFTER INSERT ON conversation_relevance_messages
BEGIN
    UPDATE conversation_relevance_state
    SET eligible_count=eligible_count+(NEW.eligible), projection_revision=projection_revision+1
    WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'message source state is unavailable') END;
END;
CREATE TRIGGER message_source_state_update AFTER UPDATE ON conversation_relevance_messages
BEGIN
    UPDATE conversation_relevance_state
    SET eligible_count=eligible_count+(NEW.eligible-OLD.eligible), projection_revision=projection_revision+1
    WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'message source state is unavailable') END;
END;
CREATE TRIGGER message_source_state_delete AFTER DELETE ON conversation_relevance_messages
BEGIN
    UPDATE conversation_relevance_state
    SET eligible_count=eligible_count+(-OLD.eligible), projection_revision=projection_revision+1
    WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'message source state is unavailable') END;
END;
