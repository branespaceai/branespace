CREATE TRIGGER agent_run_sequential_computer_operation_approvals_before_insert ON agent_run_sequential_computer_operation_approvals INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_computer_approval_shape_ins
 SET NOCOUNT ON;
DECLARE @g29ba0b38_new_remote_channel_json nvarchar(max);
 DECLARE @g29ba0b38_valid BIGINT;
 DECLARE g29ba0b38_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[remote_channel_json] FROM inserted i;
 OPEN g29ba0b38_rows;
 FETCH NEXT FROM g29ba0b38_rows INTO @g29ba0b38_new_remote_channel_json;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF @g29ba0b38_new_remote_channel_json IS NOT NULL BEGIN
        SELECT @g29ba0b38_valid=COUNT(*) WHERE ((CASE ((CASE [__core__].core_json_type(@g29ba0b38_new_remote_channel_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g29ba0b38_new_remote_channel_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END)='object');
        IF @g29ba0b38_valid<>1 BEGIN THROW 50022,'Computer approval channel projection is invalid',1; END;
    END;
 g29ba0b38_continue:
 FETCH NEXT FROM g29ba0b38_rows INTO @g29ba0b38_new_remote_channel_json;
 END;
 CLOSE g29ba0b38_rows;
 DEALLOCATE g29ba0b38_rows;
INSERT INTO agent_run_sequential_computer_operation_approvals ([schema_id],[schema_version],[approval_id],[invocation_id],[job_id],[run_id],[delegation_id],[worker_generation_id],[callback_ordinal],[predicate_ordinal],[expected_delegation_revision],[operation_id],[prospective_allowance_ordinal],[operation_request_commitment],[approval_plan_commitment],[fingerprint],[presenter_session_id],[presenter_nonce],[presenter_id],[approval_method],[state],[issued_at],[expires_at],[state_changed_at],[approved_at],[consumed_at],[invalidation_code],[remote_channel_json],[presenter_decision_proof_digest]) SELECT [schema_id],[schema_version],[approval_id],[invocation_id],[job_id],[run_id],[delegation_id],[worker_generation_id],[callback_ordinal],[predicate_ordinal],[expected_delegation_revision],[operation_id],[prospective_allowance_ordinal],[operation_request_commitment],[approval_plan_commitment],[fingerprint],[presenter_session_id],[presenter_nonce],[presenter_id],[approval_method],[state],[issued_at],[expires_at],[state_changed_at],[approved_at],[consumed_at],[invalidation_code],[remote_channel_json],[presenter_decision_proof_digest] FROM inserted;
END
/
