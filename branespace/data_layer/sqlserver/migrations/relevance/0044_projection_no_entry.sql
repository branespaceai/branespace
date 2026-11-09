-- Prospective proof-gated non-entry closure retains the dispatch-bookkeeping marker.
-- The host recovery facade requires the retired exact live child proof; old terminals stay immutable.
DECLARE @selected_name sysname, @matches int, @statement nvarchar(max);
SELECT @selected_name=MIN(name),@matches=COUNT(*) FROM sys.check_constraints
WHERE parent_object_id=OBJECT_ID('relevance_projection_operation_journal')
AND definition LIKE '%embedding_was_dispatched%' AND definition LIKE '%reserved%'
AND definition LIKE '%aborted%';
IF @matches<>1 THROW 50025,'Projection journal marker constraint differs',1;
SET @statement=N'ALTER TABLE relevance_projection_operation_journal DROP CONSTRAINT '+QUOTENAME(@selected_name)
 +N'; ALTER TABLE relevance_projection_operation_journal ADD CONSTRAINT relevance_journal_reserved_marker CHECK (state<>''reserved'' OR embedding_was_dispatched=0)';
EXEC sp_executesql @statement;
/
CREATE OR ALTER TRIGGER relevance_journal_update_guard ON relevance_projection_operation_journal AFTER UPDATE AS BEGIN SET XACT_ABORT ON; IF EXISTS (SELECT 1 FROM inserted n FULL JOIN deleted o ON n.operation_id=o.operation_id WHERE n.operation_id IS NULL OR o.operation_id IS NULL OR (o.operation_id<>n.operation_id OR o.job_id<>n.job_id OR o.operation_digest<>n.operation_digest OR o.operation_kind<>n.operation_kind OR o.opening_acquisition_generation<>n.opening_acquisition_generation OR o.opening_checkpoint_revision<>n.opening_checkpoint_revision OR o.opening_target_revision<>n.opening_target_revision OR o.target_corpus_revision<>n.target_corpus_revision OR o.from_revision<>n.from_revision OR o.through_revision<>n.through_revision OR COALESCE(o.batch_digest,'-')<>COALESCE(n.batch_digest,'-') OR o.opened_at<>n.opened_at OR COALESCE(o.execute_request_digest,'-')<>COALESCE(n.execute_request_digest,'-') OR n.revision<>o.revision+1 OR NOT ((o.state='reserved' AND n.state IN ('embedding_dispatched','completed','aborted','effect_unresolved')) OR (o.state='embedding_dispatched' AND n.state IN ('completed','aborted','effect_unresolved'))) OR (n.state<>'embedding_dispatched' AND n.embedding_was_dispatched<>o.embedding_was_dispatched))) THROW 50025,'Projection journal transition conflicts',1; END
/
