-- Protected per-input changes for the settled queue inventory prefix.
BEGIN
 EXECUTE IMMEDIATE 'ALTER TABLE worker_wake_state ADD input_projection_revision NUMBER(19) DEFAULT 0 NOT NULL';
 EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_00B88E5309E6 COMPILE';
END;
/
CREATE TABLE input_projection_changes(input_id VARCHAR2(36 BYTE) PRIMARY KEY,revision NUMBER(19) NOT NULL)
/
CREATE INDEX input_projection_change_revision ON input_projection_changes(revision,input_id)
/
CREATE INDEX input_worker_state_lookup ON conversation_pending_inputs(state,input_id)
/
CREATE OR REPLACE TRIGGER input_projection_changed AFTER INSERT OR UPDATE OR DELETE ON conversation_pending_inputs FOR EACH ROW
DECLARE revision_value NUMBER(19);
BEGIN
 UPDATE worker_wake_state SET input_projection_revision=input_projection_revision+1 WHERE singleton=1 AND input_projection_revision<9223372036854775807 RETURNING input_projection_revision INTO revision_value;
 IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Worker change clock is unavailable'); END IF;
 IF DELETING OR UPDATING THEN
  MERGE INTO input_projection_changes target USING (SELECT CASE WHEN LENGTH(:OLD.input_id)=36 THEN :OLD.input_id ELSE '#' END AS input_id FROM dual) selected ON (target.input_id=selected.input_id)
  WHEN MATCHED THEN UPDATE SET revision=revision_value WHEN NOT MATCHED THEN INSERT(input_id,revision) VALUES(selected.input_id,revision_value);
 END IF;
 IF INSERTING OR UPDATING THEN
  MERGE INTO input_projection_changes target USING (SELECT CASE WHEN LENGTH(:NEW.input_id)=36 THEN :NEW.input_id ELSE '#' END AS input_id FROM dual) selected ON (target.input_id=selected.input_id)
  WHEN MATCHED THEN UPDATE SET revision=revision_value WHEN NOT MATCHED THEN INSERT(input_id,revision) VALUES(selected.input_id,revision_value);
 END IF;
END;
/
CREATE TRIGGER ORACLE_CHANGED_02094A366FF1 BEFORE INSERT OR UPDATE OR DELETE ON input_projection_changes BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
