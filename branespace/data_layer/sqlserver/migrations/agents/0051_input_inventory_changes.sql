-- Protected per-input changes for the settled queue inventory prefix.
ALTER TABLE worker_wake_state ADD input_projection_revision bigint DEFAULT 0 NOT NULL
/
CREATE TABLE input_projection_changes(input_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY,revision bigint NOT NULL)
/
CREATE INDEX input_projection_change_revision ON input_projection_changes(revision,input_id)
/
CREATE INDEX input_worker_state_lookup ON conversation_pending_inputs(state,input_id)
/
CREATE OR ALTER TRIGGER input_projection_changed ON conversation_pending_inputs AFTER INSERT,UPDATE,DELETE AS
BEGIN
 SET XACT_ABORT ON; SET NOCOUNT ON;
 IF NOT EXISTS(SELECT 1 FROM inserted) AND NOT EXISTS(SELECT 1 FROM deleted) RETURN;
 UPDATE worker_wake_state SET input_projection_revision=input_projection_revision+1 WHERE singleton=1 AND input_projection_revision<9223372036854775807;
 IF @@ROWCOUNT<>1 THROW 50023,'Worker change clock is unavailable',1;
 DECLARE @revision bigint=(SELECT input_projection_revision FROM worker_wake_state WHERE singleton=1);
 MERGE input_projection_changes AS target USING (
  SELECT CASE WHEN DATALENGTH(input_id)=72 THEN input_id ELSE N'#' END AS input_id FROM inserted
  UNION SELECT CASE WHEN DATALENGTH(input_id)=72 THEN input_id ELSE N'#' END FROM deleted
 ) AS selected ON target.input_id=selected.input_id
 WHEN MATCHED THEN UPDATE SET revision=@revision
 WHEN NOT MATCHED THEN INSERT(input_id,revision) VALUES(selected.input_id,@revision);
END
/
CREATE OR ALTER TRIGGER core_changed_c197153b6c85b467 ON input_projection_changes AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
