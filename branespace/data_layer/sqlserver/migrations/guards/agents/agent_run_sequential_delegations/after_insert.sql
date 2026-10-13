CREATE TRIGGER agent_run_sequential_delegations_after_insert ON agent_run_sequential_delegations AFTER INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- sequential_prefix_initialize
 SET NOCOUNT ON;
DECLARE @gc4ed52ed_new_delegation_id nvarchar(36);
 DECLARE @gc4ed52ed_new_run_id nvarchar(36);
 DECLARE gc4ed52ed_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[delegation_id],i.[run_id] FROM inserted i;
 OPEN gc4ed52ed_rows;
 FETCH NEXT FROM gc4ed52ed_rows INTO @gc4ed52ed_new_delegation_id,@gc4ed52ed_new_run_id;
 WHILE @@FETCH_STATUS=0 BEGIN
INSERT INTO agent_run_sequential_move_prefixes(delegation_id,run_id) VALUES (@gc4ed52ed_new_delegation_id,@gc4ed52ed_new_run_id);
 gc4ed52ed_continue:
 FETCH NEXT FROM gc4ed52ed_rows INTO @gc4ed52ed_new_delegation_id,@gc4ed52ed_new_run_id;
 END;
 CLOSE gc4ed52ed_rows;
 DEALLOCATE gc4ed52ed_rows;

END
/
