-- Derived eligible-message cardinality; canonical events and corpus revisions are unchanged.
CREATE TABLE conversation_relevance_state (
    singleton BIGINT NOT NULL PRIMARY KEY CHECK (singleton=1),
    eligible_count BIGINT NOT NULL CHECK (eligible_count>=0),
    projection_revision BIGINT NOT NULL CHECK (projection_revision>=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO conversation_relevance_state
SELECT 1, COUNT(*), 0 FROM conversation_relevance_messages WHERE eligible=1
/
CREATE TRIGGER message_source_state_insert AFTER INSERT ON conversation_relevance_messages FOR EACH ROW
BEGIN
    UPDATE conversation_relevance_state
    SET eligible_count=eligible_count+(NEW.eligible), projection_revision=projection_revision+1
    WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024, MESSAGE_TEXT='message source state is unavailable'; END IF;
END
/
CREATE TRIGGER message_source_state_update AFTER UPDATE ON conversation_relevance_messages FOR EACH ROW
BEGIN
    UPDATE conversation_relevance_state
    SET eligible_count=eligible_count+(NEW.eligible-OLD.eligible), projection_revision=projection_revision+1
    WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024, MESSAGE_TEXT='message source state is unavailable'; END IF;
END
/
CREATE TRIGGER message_source_state_delete AFTER DELETE ON conversation_relevance_messages FOR EACH ROW
BEGIN
    UPDATE conversation_relevance_state
    SET eligible_count=eligible_count+(-OLD.eligible), projection_revision=projection_revision+1
    WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024, MESSAGE_TEXT='message source state is unavailable'; END IF;
END
/
CREATE TRIGGER mysql_changed_1e87887c07658185 BEFORE INSERT ON conversation_relevance_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_17208b193e9d4d11 BEFORE UPDATE ON conversation_relevance_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_16972680e81f6673 BEFORE DELETE ON conversation_relevance_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
