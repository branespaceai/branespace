-- Prospective proof-gated non-entry closure retains the dispatch-bookkeeping marker.
-- The host recovery facade requires the retired exact live child proof; old terminals stay immutable.
PRAGMA defer_foreign_keys=ON;
CREATE TABLE relevance_journal_no_entry_new (
    operation_id TEXT NOT NULL PRIMARY KEY,
    job_id TEXT NOT NULL,
    operation_digest TEXT NOT NULL UNIQUE,
    operation_kind TEXT NOT NULL,
    opening_acquisition_generation INTEGER NOT NULL,
    opening_checkpoint_revision INTEGER NOT NULL,
    opening_target_revision INTEGER NOT NULL,
    target_corpus_revision INTEGER NOT NULL,
    from_revision INTEGER NOT NULL,
    through_revision INTEGER NOT NULL,
    batch_digest TEXT,
    opened_at TEXT NOT NULL,
    execute_request_digest TEXT,
    recovery_request_digest TEXT,
    state TEXT NOT NULL,
    embedding_was_dispatched INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    response_payload TEXT,
    UNIQUE (job_id,operation_id),
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    CHECK (operation_kind IN ('seed','apply','finalize')),
    CHECK (opening_acquisition_generation BETWEEN 1 AND 9007199254740991),
    CHECK (opening_checkpoint_revision BETWEEN 0 AND 9007199254740991),
    CHECK (opening_target_revision BETWEEN 0 AND 9007199254740991),
    CHECK (target_corpus_revision BETWEEN 0 AND 9007199254740991),
    CHECK (from_revision BETWEEN 0 AND 9007199254740991),
    CHECK (through_revision BETWEEN 0 AND 9007199254740991),
    CHECK (revision BETWEEN 0 AND 9007199254740991),
    CHECK ((operation_kind='apply' AND batch_digest IS NOT NULL AND from_revision>=1 AND through_revision>=from_revision AND through_revision<=target_corpus_revision) OR (operation_kind='seed' AND batch_digest IS NULL AND from_revision=0) OR (operation_kind='finalize' AND batch_digest IS NULL AND from_revision=target_corpus_revision AND through_revision=target_corpus_revision)),
    CHECK (state IN ('reserved','embedding_dispatched','completed','aborted','effect_unresolved')),
    CHECK (embedding_was_dispatched IN (0,1)),
    CHECK (operation_kind='apply' OR embedding_was_dispatched=0),
    CHECK (state<>'reserved' OR embedding_was_dispatched=0),
    CHECK (state<>'embedding_dispatched' OR embedding_was_dispatched=1),
    CHECK (state IN ('aborted','effect_unresolved') OR execute_request_digest IS NOT NULL),
    CHECK ((state IN ('aborted','effect_unresolved') AND recovery_request_digest IS NOT NULL) OR (state NOT IN ('aborted','effect_unresolved') AND recovery_request_digest IS NULL)),
    CHECK ((state IN ('reserved','embedding_dispatched') AND response_payload IS NULL) OR (state IN ('completed','aborted','effect_unresolved') AND response_payload IS NOT NULL)),
    CHECK (response_payload IS NULL OR (json_valid(response_payload) AND json_type(response_payload)='object' AND length(response_payload)<=65536))
) STRICT;
INSERT INTO relevance_journal_no_entry_new SELECT * FROM relevance_projection_operation_journal;
DROP TABLE relevance_projection_operation_journal;
ALTER TABLE relevance_journal_no_entry_new RENAME TO relevance_projection_operation_journal;
CREATE TRIGGER relevance_journal_delete_guard BEFORE DELETE ON relevance_projection_operation_journal BEGIN SELECT RAISE(ABORT,'Projection journal history is retained'); END;
CREATE TRIGGER relevance_journal_update_guard BEFORE UPDATE ON relevance_projection_operation_journal WHEN (OLD.operation_id<>NEW.operation_id OR OLD.job_id<>NEW.job_id OR OLD.operation_digest<>NEW.operation_digest OR OLD.operation_kind<>NEW.operation_kind OR OLD.opening_acquisition_generation<>NEW.opening_acquisition_generation OR OLD.opening_checkpoint_revision<>NEW.opening_checkpoint_revision OR OLD.opening_target_revision<>NEW.opening_target_revision OR OLD.target_corpus_revision<>NEW.target_corpus_revision OR OLD.from_revision<>NEW.from_revision OR OLD.through_revision<>NEW.through_revision OR COALESCE(OLD.batch_digest,'-')<>COALESCE(NEW.batch_digest,'-') OR OLD.opened_at<>NEW.opened_at OR COALESCE(OLD.execute_request_digest,'-')<>COALESCE(NEW.execute_request_digest,'-') OR NEW.revision<>OLD.revision+1 OR NOT ((OLD.state='reserved' AND NEW.state IN ('embedding_dispatched','completed','aborted','effect_unresolved')) OR (OLD.state='embedding_dispatched' AND NEW.state IN ('completed','aborted','effect_unresolved'))) OR (NEW.state<>'embedding_dispatched' AND NEW.embedding_was_dispatched<>OLD.embedding_was_dispatched)) BEGIN SELECT RAISE(ABORT,'Projection journal transition conflicts'); END;
CREATE TRIGGER "sc_relevance_projection_operation_journal_i" BEFORE INSERT ON "relevance_projection_operation_journal" BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_relevance_projection_operation_journal_u" BEFORE UPDATE ON "relevance_projection_operation_journal" BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_relevance_projection_operation_journal_d" BEFORE DELETE ON "relevance_projection_operation_journal" BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
-- DROP/recreate leaves SQLite's deferred drop counter even after the same keys
-- are restored. Audit the entire resulting FK graph before ending deferral;
-- an unrelated dangling reference aborts and rolls back this migration too.
CREATE TABLE relevance_no_entry_fk_guard (violations INTEGER NOT NULL CHECK(violations=0));
INSERT INTO relevance_no_entry_fk_guard SELECT COUNT(*) FROM pragma_foreign_key_check;
DROP TABLE relevance_no_entry_fk_guard;
PRAGMA defer_foreign_keys=OFF;
