CREATE TRIGGER computer_supervised_challenges_before_update ON computer_supervised_challenges INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- direct_challenge_admission_update
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[challenge_id])=CONVERT(varbinary(max),d.[challenge_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @gb0ffbc73_new_authority_scope nvarchar(max);
 DECLARE @gb0ffbc73_new_physical_resource_lock_id nvarchar(71);
 DECLARE @gb0ffbc73_new_state nvarchar(256);
 DECLARE @gb0ffbc73_old_challenge_id nvarchar(36);
 DECLARE @gb0ffbc73_active_count BIGINT;
 DECLARE @gb0ffbc73_tuple_count BIGINT;
 DECLARE gb0ffbc73_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[authority_scope],i.[physical_resource_lock_id],i.[state],d.[challenge_id] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[challenge_id])=CONVERT(varbinary(max),d.[challenge_id]);
 OPEN gb0ffbc73_rows;
 FETCH NEXT FROM gb0ffbc73_rows INTO @gb0ffbc73_new_authority_scope,@gb0ffbc73_new_physical_resource_lock_id,@gb0ffbc73_new_state,@gb0ffbc73_old_challenge_id;
 WHILE @@FETCH_STATUS=0 BEGIN

    
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF @@ROWCOUNT<>1 BEGIN THROW 50021,'Challenge writer gate is unavailable',1; END;
    IF @gb0ffbc73_new_state IN ('prepared','approved') BEGIN
        SELECT @gb0ffbc73_active_count=(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>@gb0ffbc73_old_challenge_id)
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')) ;
        IF @gb0ffbc73_active_count>=256 BEGIN THROW 50021,'Shared challenge active limit reached',1; END;
        SELECT @gb0ffbc73_tuple_count=(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>@gb0ffbc73_old_challenge_id
                    AND authority_scope=@gb0ffbc73_new_authority_scope AND physical_resource_lock_id=@gb0ffbc73_new_physical_resource_lock_id)
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=@gb0ffbc73_new_authority_scope AND physical_resource_lock_id=@gb0ffbc73_new_physical_resource_lock_id) ;
        IF @gb0ffbc73_tuple_count<>0 BEGIN THROW 50021,'Shared challenge tuple is already active',1; END;
    END;
 gb0ffbc73_continue:
 FETCH NEXT FROM gb0ffbc73_rows INTO @gb0ffbc73_new_authority_scope,@gb0ffbc73_new_physical_resource_lock_id,@gb0ffbc73_new_state,@gb0ffbc73_old_challenge_id;
 END;
 CLOSE gb0ffbc73_rows;
 DEALLOCATE gb0ffbc73_rows;
UPDATE target SET [schema_id]=i.[schema_id],[profile_id]=i.[profile_id],[state]=i.[state],[actor_id]=i.[actor_id],[command_name]=i.[command_name],[command_origin]=i.[command_origin],[authority_scope]=i.[authority_scope],[presenter_id]=i.[presenter_id],[approval_method]=i.[approval_method],[host_generation_id]=i.[host_generation_id],[resource_reference]=i.[resource_reference],[physical_resource_lock_id]=i.[physical_resource_lock_id],[binding_digest]=i.[binding_digest],[policy_digest]=i.[policy_digest],[limits_digest]=i.[limits_digest],[plan_commitment]=i.[plan_commitment],[fingerprint]=i.[fingerprint],[request_schema_id]=i.[request_schema_id],[warning_id]=i.[warning_id],[issued_at]=i.[issued_at],[expires_at]=i.[expires_at],[state_changed_at]=i.[state_changed_at],[approved_at]=i.[approved_at],[consumed_at]=i.[consumed_at],[authority_id]=i.[authority_id],[operation_id]=i.[operation_id],[invalidation_code]=i.[invalidation_code] FROM computer_supervised_challenges target JOIN inserted i ON CONVERT(varbinary(max),target.[challenge_id])=CONVERT(varbinary(max),i.[challenge_id]);
END
/
