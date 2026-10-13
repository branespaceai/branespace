CREATE TRIGGER agent_run_sequential_computer_operation_approvals_before_update ON agent_run_sequential_computer_operation_approvals INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_computer_approval_shape_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[approval_id])=CONVERT(varbinary(max),d.[approval_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g452ad5aa_new_remote_channel_json nvarchar(max);
 DECLARE @g452ad5aa_valid BIGINT;
 DECLARE g452ad5aa_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[remote_channel_json] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[approval_id])=CONVERT(varbinary(max),d.[approval_id]);
 OPEN g452ad5aa_rows;
 FETCH NEXT FROM g452ad5aa_rows INTO @g452ad5aa_new_remote_channel_json;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF @g452ad5aa_new_remote_channel_json IS NOT NULL BEGIN
        SELECT @g452ad5aa_valid=COUNT(*) WHERE ((CASE ((CASE [__core__].core_json_type(@g452ad5aa_new_remote_channel_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g452ad5aa_new_remote_channel_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='object');
        IF @g452ad5aa_valid<>1 BEGIN THROW 50022,'Computer approval channel projection is invalid',1; END;
    END;
 g452ad5aa_continue:
 FETCH NEXT FROM g452ad5aa_rows INTO @g452ad5aa_new_remote_channel_json;
 END;
 CLOSE g452ad5aa_rows;
 DEALLOCATE g452ad5aa_rows;
UPDATE target SET [schema_id]=i.[schema_id],[schema_version]=i.[schema_version],[invocation_id]=i.[invocation_id],[job_id]=i.[job_id],[run_id]=i.[run_id],[delegation_id]=i.[delegation_id],[worker_generation_id]=i.[worker_generation_id],[callback_ordinal]=i.[callback_ordinal],[predicate_ordinal]=i.[predicate_ordinal],[expected_delegation_revision]=i.[expected_delegation_revision],[operation_id]=i.[operation_id],[prospective_allowance_ordinal]=i.[prospective_allowance_ordinal],[operation_request_commitment]=i.[operation_request_commitment],[approval_plan_commitment]=i.[approval_plan_commitment],[fingerprint]=i.[fingerprint],[presenter_session_id]=i.[presenter_session_id],[presenter_nonce]=i.[presenter_nonce],[presenter_id]=i.[presenter_id],[approval_method]=i.[approval_method],[state]=i.[state],[issued_at]=i.[issued_at],[expires_at]=i.[expires_at],[state_changed_at]=i.[state_changed_at],[approved_at]=i.[approved_at],[consumed_at]=i.[consumed_at],[invalidation_code]=i.[invalidation_code],[remote_channel_json]=i.[remote_channel_json],[presenter_decision_proof_digest]=i.[presenter_decision_proof_digest] FROM agent_run_sequential_computer_operation_approvals target JOIN inserted i ON CONVERT(varbinary(max),target.[approval_id])=CONVERT(varbinary(max),i.[approval_id]);
END
/
