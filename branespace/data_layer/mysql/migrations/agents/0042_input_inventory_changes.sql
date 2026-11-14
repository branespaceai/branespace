-- Protected per-input changes for the settled queue inventory prefix.
ALTER TABLE worker_wake_state ADD COLUMN input_projection_revision BIGINT DEFAULT 0 NOT NULL
/
CREATE TABLE input_projection_changes(input_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin PRIMARY KEY,revision BIGINT NOT NULL)
/
CREATE INDEX input_projection_change_revision ON input_projection_changes(revision,input_id)
/
CREATE INDEX input_worker_state_lookup ON conversation_pending_inputs(state,input_id)
/
CREATE TRIGGER input_projection_changed_i AFTER INSERT ON conversation_pending_inputs FOR EACH ROW BEGIN DECLARE revision_value BIGINT; UPDATE worker_wake_state SET input_projection_revision=input_projection_revision+1 WHERE singleton=1 AND input_projection_revision<9223372036854775807; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Worker change clock is unavailable'; END IF; SELECT input_projection_revision INTO revision_value FROM worker_wake_state WHERE singleton=1; INSERT INTO input_projection_changes VALUES(CASE WHEN CHAR_LENGTH(NEW.input_id)=36 THEN NEW.input_id ELSE '#' END,revision_value) ON DUPLICATE KEY UPDATE revision=revision_value; END
/
CREATE TRIGGER input_projection_changed_u AFTER UPDATE ON conversation_pending_inputs FOR EACH ROW BEGIN DECLARE revision_value BIGINT; UPDATE worker_wake_state SET input_projection_revision=input_projection_revision+1 WHERE singleton=1 AND input_projection_revision<9223372036854775807; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Worker change clock is unavailable'; END IF; SELECT input_projection_revision INTO revision_value FROM worker_wake_state WHERE singleton=1; INSERT INTO input_projection_changes VALUES(CASE WHEN CHAR_LENGTH(OLD.input_id)=36 THEN OLD.input_id ELSE '#' END,revision_value) ON DUPLICATE KEY UPDATE revision=revision_value; INSERT INTO input_projection_changes VALUES(CASE WHEN CHAR_LENGTH(NEW.input_id)=36 THEN NEW.input_id ELSE '#' END,revision_value) ON DUPLICATE KEY UPDATE revision=revision_value; END
/
CREATE TRIGGER input_projection_changed_d AFTER DELETE ON conversation_pending_inputs FOR EACH ROW BEGIN DECLARE revision_value BIGINT; UPDATE worker_wake_state SET input_projection_revision=input_projection_revision+1 WHERE singleton=1 AND input_projection_revision<9223372036854775807; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Worker change clock is unavailable'; END IF; SELECT input_projection_revision INTO revision_value FROM worker_wake_state WHERE singleton=1; INSERT INTO input_projection_changes VALUES(CASE WHEN CHAR_LENGTH(OLD.input_id)=36 THEN OLD.input_id ELSE '#' END,revision_value) ON DUPLICATE KEY UPDATE revision=revision_value; END
/
CREATE TRIGGER mysql_changed_07ae3291a864ef1d BEFORE INSERT ON input_projection_changes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_7007521506bac0d2 BEFORE UPDATE ON input_projection_changes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_5260c0f4ef2b4aa7 BEFORE DELETE ON input_projection_changes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
