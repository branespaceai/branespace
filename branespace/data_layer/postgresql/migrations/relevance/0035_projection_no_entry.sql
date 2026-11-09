-- Prospective proof-gated non-entry closure retains the dispatch-bookkeeping marker.
-- The host recovery facade requires the retired exact live child proof; old terminals stay immutable.
DO $$ DECLARE selected_name text; matches bigint; BEGIN
 SELECT min(conname),count(*) INTO selected_name,matches FROM pg_constraint
 WHERE conrelid='relevance_projection_operation_journal'::regclass AND contype='c'
 AND pg_get_constraintdef(oid) LIKE '%embedding_was_dispatched%'
 AND pg_get_constraintdef(oid) LIKE '%reserved%' AND pg_get_constraintdef(oid) LIKE '%aborted%';
 IF matches<>1 THEN RAISE EXCEPTION 'Projection journal marker constraint differs'; END IF;
 EXECUTE format('ALTER TABLE relevance_projection_operation_journal DROP CONSTRAINT %I',selected_name);
 ALTER TABLE relevance_projection_operation_journal ADD CONSTRAINT relevance_journal_reserved_marker
 CHECK (state<>'reserved' OR embedding_was_dispatched=0);
END; $$;
CREATE OR REPLACE FUNCTION relevance_journal_guard() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Projection journal history is retained'; END IF; IF (OLD.operation_id<>NEW.operation_id OR OLD.job_id<>NEW.job_id OR OLD.operation_digest<>NEW.operation_digest OR OLD.operation_kind<>NEW.operation_kind OR OLD.opening_acquisition_generation<>NEW.opening_acquisition_generation OR OLD.opening_checkpoint_revision<>NEW.opening_checkpoint_revision OR OLD.opening_target_revision<>NEW.opening_target_revision OR OLD.target_corpus_revision<>NEW.target_corpus_revision OR OLD.from_revision<>NEW.from_revision OR OLD.through_revision<>NEW.through_revision OR COALESCE(OLD.batch_digest,'-')<>COALESCE(NEW.batch_digest,'-') OR OLD.opened_at<>NEW.opened_at OR COALESCE(OLD.execute_request_digest,'-')<>COALESCE(NEW.execute_request_digest,'-') OR NEW.revision<>OLD.revision+1 OR NOT ((OLD.state='reserved' AND NEW.state IN ('embedding_dispatched','completed','aborted','effect_unresolved')) OR (OLD.state='embedding_dispatched' AND NEW.state IN ('completed','aborted','effect_unresolved'))) OR (NEW.state<>'embedding_dispatched' AND NEW.embedding_was_dispatched<>OLD.embedding_was_dispatched)) THEN RAISE EXCEPTION 'Projection journal transition conflicts'; END IF; RETURN NEW; END; $$;
