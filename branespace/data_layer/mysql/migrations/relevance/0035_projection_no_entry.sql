-- Prospective proof-gated non-entry closure retains the dispatch-bookkeeping marker.
-- The host recovery facade requires the retired exact live child proof; old terminals stay immutable.
SET @brane_projection_marker_sql=(SELECT IF(COUNT(*)=1,
 CONCAT('ALTER TABLE relevance_projection_operation_journal DROP CHECK `',REPLACE(MAX(c.CONSTRAINT_NAME),'`','``'),
 '` , ADD CONSTRAINT relevance_journal_reserved_marker CHECK (state<>''reserved'' OR embedding_was_dispatched=0)'),
 'INVALID PROJECTION JOURNAL MARKER CONSTRAINT')
 FROM information_schema.CHECK_CONSTRAINTS c JOIN information_schema.TABLE_CONSTRAINTS t
 ON t.CONSTRAINT_SCHEMA=c.CONSTRAINT_SCHEMA AND t.CONSTRAINT_NAME=c.CONSTRAINT_NAME
 WHERE t.CONSTRAINT_SCHEMA=DATABASE() AND t.TABLE_NAME='relevance_projection_operation_journal'
 AND c.CHECK_CLAUSE LIKE '%embedding_was_dispatched%' AND c.CHECK_CLAUSE LIKE '%reserved%'
 AND c.CHECK_CLAUSE LIKE '%aborted%')
/
PREPARE brane_projection_marker FROM @brane_projection_marker_sql
/
EXECUTE brane_projection_marker
/
DEALLOCATE PREPARE brane_projection_marker
/
SET @brane_projection_marker_sql=NULL
/
DROP TRIGGER relevance_journal_update_guard
/
CREATE TRIGGER relevance_journal_update_guard BEFORE UPDATE ON relevance_projection_operation_journal FOR EACH ROW PRECEDES mysql_changed_70e675a0a2e04b97 BEGIN IF (OLD.operation_id<>NEW.operation_id OR OLD.job_id<>NEW.job_id OR OLD.operation_digest<>NEW.operation_digest OR OLD.operation_kind<>NEW.operation_kind OR OLD.opening_acquisition_generation<>NEW.opening_acquisition_generation OR OLD.opening_checkpoint_revision<>NEW.opening_checkpoint_revision OR OLD.opening_target_revision<>NEW.opening_target_revision OR OLD.target_corpus_revision<>NEW.target_corpus_revision OR OLD.from_revision<>NEW.from_revision OR OLD.through_revision<>NEW.through_revision OR COALESCE(OLD.batch_digest,'-')<>COALESCE(NEW.batch_digest,'-') OR OLD.opened_at<>NEW.opened_at OR COALESCE(OLD.execute_request_digest,'-')<>COALESCE(NEW.execute_request_digest,'-') OR NEW.revision<>OLD.revision+1 OR NOT ((OLD.state='reserved' AND NEW.state IN ('embedding_dispatched','completed','aborted','effect_unresolved')) OR (OLD.state='embedding_dispatched' AND NEW.state IN ('completed','aborted','effect_unresolved'))) OR (NEW.state<>'embedding_dispatched' AND NEW.embedding_was_dispatched<>OLD.embedding_was_dispatched)) THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025,MESSAGE_TEXT='Projection journal transition conflicts'; END IF; END
/
