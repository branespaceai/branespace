-- Rebuildable candidate locator. Canonical event decoding and graph validation
-- remain mandatory; duplicate keys must not hide a competing operation.
CREATE TABLE context_summary_candidates (
    operation_id TEXT NOT NULL COLLATE BINARY,
    event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    PRIMARY KEY(operation_id,event_sequence)
) WITHOUT ROWID;
INSERT INTO context_summary_candidates(operation_id,event_sequence)
SELECT DISTINCT operation.value,e.sequence FROM events e,json_each(e.payload_json) operation
WHERE e.event_type='kernel.context.unit.recorded'
  AND operation.key='operation_id' AND operation.type='text'
  AND (NOT EXISTS (SELECT 1 FROM json_each(e.payload_json) s WHERE s.key='summary_id')
       OR EXISTS (SELECT 1 FROM json_each(e.payload_json) s WHERE s.key='summary_id' AND s.type!='null'));
CREATE TRIGGER context_summary_candidate_insert AFTER INSERT ON events
WHEN NEW.event_type='kernel.context.unit.recorded'
BEGIN
    INSERT INTO context_summary_candidates(operation_id,event_sequence)
    SELECT DISTINCT operation.value,NEW.sequence FROM json_each(NEW.payload_json) operation
    WHERE operation.key='operation_id' AND operation.type='text'
      AND (NOT EXISTS (SELECT 1 FROM json_each(NEW.payload_json) s WHERE s.key='summary_id')
           OR EXISTS (SELECT 1 FROM json_each(NEW.payload_json) s WHERE s.key='summary_id' AND s.type!='null'));
END;
CREATE TRIGGER "sc_context_summary_candidates_i" BEFORE INSERT ON context_summary_candidates BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_context_summary_candidates_u" BEFORE UPDATE ON context_summary_candidates BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_context_summary_candidates_d" BEFORE DELETE ON context_summary_candidates BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
