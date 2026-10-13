CREATE TRIGGER computer_supervised_challenges_before_insert ON computer_supervised_challenges INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- direct_challenge_admission_insert
 SET NOCOUNT ON;
DECLARE @g6961dc5d_new_authority_scope nvarchar(max);
 DECLARE @g6961dc5d_new_physical_resource_lock_id nvarchar(71);
 DECLARE @g6961dc5d_new_state nvarchar(256);
 DECLARE @g6961dc5d_active_count BIGINT;
 DECLARE @g6961dc5d_tuple_count BIGINT;
 DECLARE g6961dc5d_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[authority_scope],i.[physical_resource_lock_id],i.[state] FROM inserted i;
 OPEN g6961dc5d_rows;
 FETCH NEXT FROM g6961dc5d_rows INTO @g6961dc5d_new_authority_scope,@g6961dc5d_new_physical_resource_lock_id,@g6961dc5d_new_state;
 WHILE @@FETCH_STATUS=0 BEGIN

    
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF @@ROWCOUNT<>1 BEGIN THROW 50021,'Challenge writer gate is unavailable',1; END;
    IF @g6961dc5d_new_state IN ('prepared','approved') BEGIN
        SELECT @g6961dc5d_active_count=(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')) ;
        IF @g6961dc5d_active_count>=256 BEGIN THROW 50021,'Shared challenge active limit reached',1; END;
        SELECT @g6961dc5d_tuple_count=(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=@g6961dc5d_new_authority_scope AND physical_resource_lock_id=@g6961dc5d_new_physical_resource_lock_id)
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=@g6961dc5d_new_authority_scope AND physical_resource_lock_id=@g6961dc5d_new_physical_resource_lock_id) ;
        IF @g6961dc5d_tuple_count<>0 BEGIN THROW 50021,'Shared challenge tuple is already active',1; END;
    END;
 g6961dc5d_continue:
 FETCH NEXT FROM g6961dc5d_rows INTO @g6961dc5d_new_authority_scope,@g6961dc5d_new_physical_resource_lock_id,@g6961dc5d_new_state;
 END;
 CLOSE g6961dc5d_rows;
 DEALLOCATE g6961dc5d_rows;
INSERT INTO computer_supervised_challenges ([schema_id],[challenge_id],[profile_id],[state],[actor_id],[command_name],[command_origin],[authority_scope],[presenter_id],[approval_method],[host_generation_id],[resource_reference],[physical_resource_lock_id],[binding_digest],[policy_digest],[limits_digest],[plan_commitment],[fingerprint],[request_schema_id],[warning_id],[issued_at],[expires_at],[state_changed_at],[approved_at],[consumed_at],[authority_id],[operation_id],[invalidation_code]) SELECT [schema_id],[challenge_id],[profile_id],[state],[actor_id],[command_name],[command_origin],[authority_scope],[presenter_id],[approval_method],[host_generation_id],[resource_reference],[physical_resource_lock_id],[binding_digest],[policy_digest],[limits_digest],[plan_commitment],[fingerprint],[request_schema_id],[warning_id],[issued_at],[expires_at],[state_changed_at],[approved_at],[consumed_at],[authority_id],[operation_id],[invalidation_code] FROM inserted;
END
/
