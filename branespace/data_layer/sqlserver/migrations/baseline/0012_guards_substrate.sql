CREATE TRIGGER core_history_deletion_exclusions_before_delete ON core_history_deletion_exclusions INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- core_exclusions_append_only_del
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
THROW 50006,'Core deletion exclusions are immutable',1;
DELETE target FROM core_history_deletion_exclusions target JOIN deleted d ON CONVERT(varbinary(max),target.[history_id])=CONVERT(varbinary(max),d.[history_id]) AND CONVERT(varbinary(max),target.[conversation_id])=CONVERT(varbinary(max),d.[conversation_id]);
END
/
CREATE TRIGGER core_history_deletion_exclusions_before_update ON core_history_deletion_exclusions INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- core_exclusions_append_only_upd
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50006,'Core deletion exclusions are immutable',1;
UPDATE target SET [source_event_id]=i.[source_event_id],[payload_digest]=i.[payload_digest] FROM core_history_deletion_exclusions target JOIN inserted i ON CONVERT(varbinary(max),target.[history_id])=CONVERT(varbinary(max),i.[history_id]) AND CONVERT(varbinary(max),target.[conversation_id])=CONVERT(varbinary(max),i.[conversation_id]);
END
/
CREATE TRIGGER core_storage_history_receipts_before_delete ON core_storage_history_receipts INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- core_history_append_only_del
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
THROW 50005,'Core history receipts are immutable',1;
DELETE target FROM core_storage_history_receipts target JOIN deleted d ON CONVERT(varbinary(max),target.[receipt_id])=CONVERT(varbinary(max),d.[receipt_id]);
END
/
CREATE TRIGGER core_storage_history_receipts_before_update ON core_storage_history_receipts INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- core_history_append_only_upd
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50005,'Core history receipts are immutable',1;
UPDATE target SET [kind]=i.[kind],[source_event_id]=i.[source_event_id],[payload_digest]=i.[payload_digest] FROM core_storage_history_receipts target JOIN inserted i ON CONVERT(varbinary(max),target.[receipt_id])=CONVERT(varbinary(max),i.[receipt_id]);
END
/
CREATE TRIGGER core_storage_identity_before_delete ON core_storage_identity INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- core_identity_append_only_del
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
THROW 50004,'Core identity is immutable',1;
DELETE target FROM core_storage_identity target JOIN deleted d ON CONVERT(varbinary(max),target.[singleton])=CONVERT(varbinary(max),d.[singleton]);
END
/
CREATE TRIGGER core_storage_identity_before_update ON core_storage_identity INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- core_identity_append_only_upd
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50004,'Core identity is immutable',1;
UPDATE target SET [store_id]=i.[store_id],[history_id]=i.[history_id],[initialization_id]=i.[initialization_id],[bootstrap_digest]=i.[bootstrap_digest],[source_event_id]=i.[source_event_id] FROM core_storage_identity target JOIN inserted i ON CONVERT(varbinary(max),target.[singleton])=CONVERT(varbinary(max),i.[singleton]);
END
/
CREATE TRIGGER local_shell_browser_bindings_before_update ON local_shell_browser_bindings INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- shell_binding_lifecycle
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[binding_id])=CONVERT(varbinary(max),d.[binding_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g67bd6d6b_new_actor_id nvarchar(19);
 DECLARE @g67bd6d6b_new_binding_brane_id nvarchar(36);
 DECLARE @g67bd6d6b_new_binding_id nvarchar(36);
 DECLARE @g67bd6d6b_new_credential_schema nvarchar(46);
 DECLARE @g67bd6d6b_new_installation_id nvarchar(36);
 DECLARE @g67bd6d6b_new_public_spki_base64url nvarchar(122);
 DECLARE @g67bd6d6b_new_registered_at nvarchar(24);
 DECLARE @g67bd6d6b_new_registered_event_id nvarchar(512);
 DECLARE @g67bd6d6b_new_registration_grant_id nvarchar(36);
 DECLARE @g67bd6d6b_new_registration_request_id nvarchar(36);
 DECLARE @g67bd6d6b_new_shell_origin nvarchar(22);
 DECLARE @g67bd6d6b_old_actor_id nvarchar(19);
 DECLARE @g67bd6d6b_old_binding_brane_id nvarchar(36);
 DECLARE @g67bd6d6b_old_binding_id nvarchar(36);
 DECLARE @g67bd6d6b_old_credential_schema nvarchar(46);
 DECLARE @g67bd6d6b_old_installation_id nvarchar(36);
 DECLARE @g67bd6d6b_old_lifecycle_state nvarchar(7);
 DECLARE @g67bd6d6b_old_public_spki_base64url nvarchar(122);
 DECLARE @g67bd6d6b_old_registered_at nvarchar(24);
 DECLARE @g67bd6d6b_old_registered_event_id nvarchar(512);
 DECLARE @g67bd6d6b_old_registration_grant_id nvarchar(36);
 DECLARE @g67bd6d6b_old_registration_request_id nvarchar(36);
 DECLARE @g67bd6d6b_old_shell_origin nvarchar(22);
 DECLARE g67bd6d6b_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[actor_id],i.[binding_brane_id],i.[binding_id],i.[credential_schema],i.[installation_id],i.[public_spki_base64url],i.[registered_at],i.[registered_event_id],i.[registration_grant_id],i.[registration_request_id],i.[shell_origin],d.[actor_id],d.[binding_brane_id],d.[binding_id],d.[credential_schema],d.[installation_id],d.[lifecycle_state],d.[public_spki_base64url],d.[registered_at],d.[registered_event_id],d.[registration_grant_id],d.[registration_request_id],d.[shell_origin] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[binding_id])=CONVERT(varbinary(max),d.[binding_id]);
 OPEN g67bd6d6b_rows;
 FETCH NEXT FROM g67bd6d6b_rows INTO @g67bd6d6b_new_actor_id,@g67bd6d6b_new_binding_brane_id,@g67bd6d6b_new_binding_id,@g67bd6d6b_new_credential_schema,@g67bd6d6b_new_installation_id,@g67bd6d6b_new_public_spki_base64url,@g67bd6d6b_new_registered_at,@g67bd6d6b_new_registered_event_id,@g67bd6d6b_new_registration_grant_id,@g67bd6d6b_new_registration_request_id,@g67bd6d6b_new_shell_origin,@g67bd6d6b_old_actor_id,@g67bd6d6b_old_binding_brane_id,@g67bd6d6b_old_binding_id,@g67bd6d6b_old_credential_schema,@g67bd6d6b_old_installation_id,@g67bd6d6b_old_lifecycle_state,@g67bd6d6b_old_public_spki_base64url,@g67bd6d6b_old_registered_at,@g67bd6d6b_old_registered_event_id,@g67bd6d6b_old_registration_grant_id,@g67bd6d6b_old_registration_request_id,@g67bd6d6b_old_shell_origin;
 WHILE @@FETCH_STATUS=0 BEGIN
IF @g67bd6d6b_old_lifecycle_state='revoked' BEGIN
        THROW 50031,'Browser binding revocation is terminal',1;
    END;
    IF @g67bd6d6b_old_binding_id<>@g67bd6d6b_new_binding_id OR @g67bd6d6b_new_binding_id IS NULL
        OR @g67bd6d6b_old_binding_brane_id<>@g67bd6d6b_new_binding_brane_id OR @g67bd6d6b_new_binding_brane_id IS NULL
        OR @g67bd6d6b_old_installation_id<>@g67bd6d6b_new_installation_id OR @g67bd6d6b_new_installation_id IS NULL
        OR @g67bd6d6b_old_actor_id<>@g67bd6d6b_new_actor_id OR @g67bd6d6b_new_actor_id IS NULL
        OR @g67bd6d6b_old_shell_origin<>@g67bd6d6b_new_shell_origin OR @g67bd6d6b_new_shell_origin IS NULL
        OR @g67bd6d6b_old_credential_schema<>@g67bd6d6b_new_credential_schema OR @g67bd6d6b_new_credential_schema IS NULL
        OR @g67bd6d6b_old_public_spki_base64url<>@g67bd6d6b_new_public_spki_base64url OR @g67bd6d6b_new_public_spki_base64url IS NULL
        OR @g67bd6d6b_old_registration_request_id<>@g67bd6d6b_new_registration_request_id OR @g67bd6d6b_new_registration_request_id IS NULL
        OR @g67bd6d6b_old_registration_grant_id<>@g67bd6d6b_new_registration_grant_id OR @g67bd6d6b_new_registration_grant_id IS NULL
        OR @g67bd6d6b_old_registered_event_id<>@g67bd6d6b_new_registered_event_id OR @g67bd6d6b_new_registered_event_id IS NULL
        OR @g67bd6d6b_old_registered_at<>@g67bd6d6b_new_registered_at OR @g67bd6d6b_new_registered_at IS NULL BEGIN
        THROW 50031,'Browser binding identity is immutable',1;
    END;
 g67bd6d6b_continue:
 FETCH NEXT FROM g67bd6d6b_rows INTO @g67bd6d6b_new_actor_id,@g67bd6d6b_new_binding_brane_id,@g67bd6d6b_new_binding_id,@g67bd6d6b_new_credential_schema,@g67bd6d6b_new_installation_id,@g67bd6d6b_new_public_spki_base64url,@g67bd6d6b_new_registered_at,@g67bd6d6b_new_registered_event_id,@g67bd6d6b_new_registration_grant_id,@g67bd6d6b_new_registration_request_id,@g67bd6d6b_new_shell_origin,@g67bd6d6b_old_actor_id,@g67bd6d6b_old_binding_brane_id,@g67bd6d6b_old_binding_id,@g67bd6d6b_old_credential_schema,@g67bd6d6b_old_installation_id,@g67bd6d6b_old_lifecycle_state,@g67bd6d6b_old_public_spki_base64url,@g67bd6d6b_old_registered_at,@g67bd6d6b_old_registered_event_id,@g67bd6d6b_old_registration_grant_id,@g67bd6d6b_old_registration_request_id,@g67bd6d6b_old_shell_origin;
 END;
 CLOSE g67bd6d6b_rows;
 DEALLOCATE g67bd6d6b_rows;
UPDATE target SET [binding_brane_id]=i.[binding_brane_id],[installation_id]=i.[installation_id],[actor_id]=i.[actor_id],[shell_origin]=i.[shell_origin],[credential_schema]=i.[credential_schema],[public_spki_base64url]=i.[public_spki_base64url],[registration_request_id]=i.[registration_request_id],[registration_grant_id]=i.[registration_grant_id],[registered_event_id]=i.[registered_event_id],[registered_at]=i.[registered_at],[lifecycle_state]=i.[lifecycle_state],[latest_lifecycle_event_id]=i.[latest_lifecycle_event_id],[revocation_request_id]=i.[revocation_request_id],[revoked_event_id]=i.[revoked_event_id],[revocation_reason_code]=i.[revocation_reason_code],[revoked_at]=i.[revoked_at],[last_used_at]=i.[last_used_at] FROM local_shell_browser_bindings target JOIN inserted i ON CONVERT(varbinary(max),target.[binding_id])=CONVERT(varbinary(max),i.[binding_id]);
END
/
CREATE TRIGGER events_before_delete ON events INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- events_append_only_del
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
THROW 50002,'Events are append-only',1;
DELETE target FROM events target JOIN deleted d ON CONVERT(varbinary(max),target.[sequence])=CONVERT(varbinary(max),d.[sequence]);
END
/
-- Native SQL Server schema; slash-only lines delimit statements.
CREATE TRIGGER events_before_insert ON events INSTEAD OF INSERT AS
BEGIN
    SET XACT_ABORT OFF;
 SET NOCOUNT ON;
    IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
    IF (SELECT COUNT(*) FROM inserted)<>1 THROW 50001,'Core event append requires one ordered fact',1;
    UPDATE core_write_serialization WITH (UPDLOCK,HOLDLOCK) SET event_head=event_head+1 WHERE singleton=1;
    IF @@ROWCOUNT<>1 THROW 50001,'Core event ordering is unavailable',1;
    -- events_native_stat_invocation
    IF EXISTS (SELECT 1 FROM inserted i JOIN events e ON CONVERT(varbinary(max),CASE WHEN i.event_type='kernel.native_stats.recorded' AND i.source='kernel.native_stats'
      THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(i.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(i.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=255 THEN CASE WHEN ((CASE [__core__].core_json_type(i.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(i.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)
    END)=CONVERT(varbinary(max),CASE WHEN e.event_type='kernel.native_stats.recorded' AND e.source='kernel.native_stats'
      THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=255 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END)
    END) WHERE e.event_type='kernel.native_stats.recorded' AND e.source='kernel.native_stats')
        THROW 50002,'Canonical event identity is already reserved',1;

    -- authorization_registration_identity
    IF EXISTS (SELECT 1 FROM inserted i JOIN events e ON CONVERT(varbinary(max),CASE WHEN i.event_type='kernel.connection_authorization.oauth.client_registration.published'
        THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(i.payload_json,N'$',N'registration_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(i.payload_json,N'$',N'registration_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(i.payload_json,N'$',N'registration_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(i.payload_json,N'$',N'registration_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END) END)=CONVERT(varbinary(max),CASE WHEN e.event_type='kernel.connection_authorization.oauth.client_registration.published'
        THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'registration_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'registration_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'registration_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'registration_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END) END) WHERE e.event_type='kernel.connection_authorization.oauth.client_registration.published')
        THROW 50002,'Canonical event identity is already reserved',1;

    -- tool_invocation_reservation
    IF EXISTS (SELECT 1 FROM inserted i JOIN events e ON CONVERT(varbinary(max),CASE WHEN i.source='kernel.agent_tools' AND i.event_type='kernel.agent_tool.invocation.reserved'
        THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(i.payload_json,N'$',N'run_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(i.payload_json,N'$',N'run_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(i.payload_json,N'$',N'run_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(i.payload_json,N'$',N'run_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END) END)=CONVERT(varbinary(max),CASE WHEN e.source='kernel.agent_tools' AND e.event_type='kernel.agent_tool.invocation.reserved'
        THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'run_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'run_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'run_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'run_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END) END) AND CONVERT(varbinary(max),CASE WHEN i.source='kernel.agent_tools' AND i.event_type='kernel.agent_tool.invocation.reserved'
        THEN (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(i.payload_json,N'$',N'call_ordinal',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))) END)=CONVERT(varbinary(max),CASE WHEN e.source='kernel.agent_tools' AND e.event_type='kernel.agent_tool.invocation.reserved'
        THEN (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(e.payload_json,N'$',N'call_ordinal',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))) END) WHERE e.source='kernel.agent_tools' AND e.event_type='kernel.agent_tool.invocation.reserved')
        THROW 50002,'Canonical event identity is already reserved',1;

    -- tool_invocation_identity
    IF EXISTS (SELECT 1 FROM inserted i JOIN events e ON CONVERT(varbinary(max),CASE WHEN i.source='kernel.agent_tools' AND i.event_type='kernel.agent_tool.invocation.reserved'
        THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(i.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(i.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(i.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(i.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END) END)=CONVERT(varbinary(max),CASE WHEN e.source='kernel.agent_tools' AND e.event_type='kernel.agent_tool.invocation.reserved'
        THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$',N'invocation_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(e.payload_json,N'$',N'invocation_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END) END) WHERE e.source='kernel.agent_tools' AND e.event_type='kernel.agent_tool.invocation.reserved')
        THROW 50002,'Canonical event identity is already reserved',1;

    -- tool_approval_consumption
    IF EXISTS (SELECT 1 FROM inserted i JOIN events e ON CONVERT(varbinary(max),CASE WHEN i.source='kernel.agent_tools' AND i.event_type='kernel.agent_tool.invocation.reserved'
        THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(i.payload_json,N'$.record.approved_record',N'approval_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(i.payload_json,N'$.record.approved_record',N'approval_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(i.payload_json,N'$.record.approved_record',N'approval_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(i.payload_json,N'$.record.approved_record',N'approval_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END) END)=CONVERT(varbinary(max),CASE WHEN e.source='kernel.agent_tools' AND e.event_type='kernel.agent_tool.invocation.reserved'
        THEN (CASE WHEN (LEN((CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.record.approved_record',N'approval_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(e.payload_json,N'$.record.approved_record',N'approval_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)+N'#')-1)<=36 THEN CASE WHEN ((CASE [__core__].core_json_type(e.payload_json,N'$.record.approved_record',N'approval_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(e.payload_json,N'$.record.approved_record',N'approval_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END END) END) WHERE e.source='kernel.agent_tools' AND e.event_type='kernel.agent_tool.invocation.reserved')
        THROW 50002,'Canonical event identity is already reserved',1;

    INSERT INTO events(sequence,id,event_type,actor_id,source,payload_json,created_at)
        SELECT gate.event_head,i.id,i.event_type,i.actor_id,i.source,i.payload_json,i.created_at
        FROM inserted i CROSS JOIN core_write_serialization gate WHERE gate.singleton=1;
END
/
CREATE TRIGGER events_before_update ON events INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- events_append_only_upd
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50002,'Events are append-only',1;
UPDATE target SET [id]=i.[id],[event_type]=i.[event_type],[actor_id]=i.[actor_id],[source]=i.[source],[payload_json]=i.[payload_json],[created_at]=i.[created_at] FROM events target JOIN inserted i ON CONVERT(varbinary(max),target.[sequence])=CONVERT(varbinary(max),i.[sequence]);
END
/
CREATE TRIGGER jobs_before_insert ON jobs INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- memory_job_guard_ins
 SET NOCOUNT ON;
DECLARE @g3e99b5a8_new_id nvarchar(36);
 DECLARE @g3e99b5a8_new_job_type nvarchar(max);
 DECLARE @g3e99b5a8_new_payload_json nvarchar(max);
 DECLARE @g3e99b5a8_new_state nvarchar(9);
 DECLARE @g3e99b5a8_present BIGINT;
 DECLARE @g3e99b5a8_invalidated BIGINT;
 DECLARE g3e99b5a8_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[id],i.[job_type],i.[payload_json],i.[state] FROM inserted i;
 OPEN g3e99b5a8_rows;
 FETCH NEXT FROM g3e99b5a8_rows INTO @g3e99b5a8_new_id,@g3e99b5a8_new_job_type,@g3e99b5a8_new_payload_json,@g3e99b5a8_new_state;
 WHILE @@FETCH_STATUS=0 BEGIN



    IF 1=0 AND NOT (NOT ((CONVERT(varbinary(max),@g3e99b5a8_new_id)=CONVERT(varbinary(max),@g3e99b5a8_new_id) OR (@g3e99b5a8_new_id IS NULL AND @g3e99b5a8_new_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g3e99b5a8_new_job_type)=CONVERT(varbinary(max),@g3e99b5a8_new_job_type) OR (@g3e99b5a8_new_job_type IS NULL AND @g3e99b5a8_new_job_type IS NULL))) OR NOT ((CONVERT(varbinary(max),@g3e99b5a8_new_payload_json)=CONVERT(varbinary(max),@g3e99b5a8_new_payload_json) OR (@g3e99b5a8_new_payload_json IS NULL AND @g3e99b5a8_new_payload_json IS NULL))) OR NOT ((CONVERT(varbinary(max),@g3e99b5a8_new_state)=CONVERT(varbinary(max),@g3e99b5a8_new_state) OR (@g3e99b5a8_new_state IS NULL AND @g3e99b5a8_new_state IS NULL)))) BEGIN GOTO g3e99b5a8_continue; END;
    IF 1=0 BEGIN
        SELECT @g3e99b5a8_present=COUNT(*) FROM memory_revectorization_job_authorizations WHERE job_id=@g3e99b5a8_new_id;
        IF @g3e99b5a8_present>0 AND (@g3e99b5a8_new_id<>@g3e99b5a8_new_id OR (CASE WHEN CONVERT(varbinary(max),@g3e99b5a8_new_job_type)=CONVERT(varbinary(max),@g3e99b5a8_new_job_type) THEN 0 WHEN @g3e99b5a8_new_job_type IS NULL OR @g3e99b5a8_new_job_type IS NULL THEN NULL ELSE 1 END)<>0
                OR (CASE WHEN CONVERT(varbinary(max),@g3e99b5a8_new_payload_json)=CONVERT(varbinary(max),@g3e99b5a8_new_payload_json) THEN 0 WHEN @g3e99b5a8_new_payload_json IS NULL OR @g3e99b5a8_new_payload_json IS NULL THEN NULL ELSE 1 END)<>0) BEGIN
            THROW 50028,'Authorized Memory Job identity is immutable',1;
        END;
    END;
    IF @g3e99b5a8_new_state IN ('completed','failed','cancelled') BEGIN
        IF 1=1 AND (CASE WHEN CONVERT(varbinary(max),@g3e99b5a8_new_job_type)=CONVERT(varbinary(max),N'memory.revectorize.v1') THEN 0 WHEN @g3e99b5a8_new_job_type IS NULL OR 'memory.revectorize.v1' IS NULL THEN NULL ELSE 1 END)=0 BEGIN
            THROW 50028,'Memory Job cannot begin terminal',1;
        END ELSE IF 1=0 AND ((CASE WHEN CONVERT(varbinary(max),@g3e99b5a8_new_job_type)=CONVERT(varbinary(max),N'memory.revectorize.v1') THEN 0 WHEN @g3e99b5a8_new_job_type IS NULL OR 'memory.revectorize.v1' IS NULL THEN NULL ELSE 1 END)=0
                OR (CASE WHEN CONVERT(varbinary(max),@g3e99b5a8_new_job_type)=CONVERT(varbinary(max),N'memory.revectorize.v1') THEN 0 WHEN @g3e99b5a8_new_job_type IS NULL OR 'memory.revectorize.v1' IS NULL THEN NULL ELSE 1 END)=0) BEGIN
            SELECT @g3e99b5a8_invalidated=COUNT(*) FROM memory_revectorization_job_authorizations WHERE job_id=@g3e99b5a8_new_id AND state='invalidated';
            IF @g3e99b5a8_invalidated<>1 BEGIN THROW 50028,'Memory authorization must be invalidated first',1; END;
        END;
    END;
 g3e99b5a8_continue:
 FETCH NEXT FROM g3e99b5a8_rows INTO @g3e99b5a8_new_id,@g3e99b5a8_new_job_type,@g3e99b5a8_new_payload_json,@g3e99b5a8_new_state;
 END;
 CLOSE g3e99b5a8_rows;
 DEALLOCATE g3e99b5a8_rows;

 SET NOCOUNT ON;
-- jobs_relevance_projection_terminal_insert_guard
 SET NOCOUNT ON;
DECLARE @g87205435_new_job_type nvarchar(max);
 DECLARE @g87205435_new_state nvarchar(9);
 DECLARE @g87205435_valid BIGINT;
 DECLARE g87205435_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[job_type],i.[state] FROM inserted i;
 OPEN g87205435_rows;
 FETCH NEXT FROM g87205435_rows INTO @g87205435_new_job_type,@g87205435_new_state;
 WHILE @@FETCH_STATUS=0 BEGIN


    SELECT @g87205435_valid=COUNT(*) WHERE
        NOT (((CASE WHEN CONVERT(varbinary(max),@g87205435_new_job_type)=CONVERT(varbinary(max),N'relevance.projection.host_local.v1') THEN 0 WHEN @g87205435_new_job_type IS NULL OR 'relevance.projection.host_local.v1' IS NULL THEN NULL ELSE 1 END)=0 AND @g87205435_new_state IN (
        'completed' , 'failed' , 'cancelled' )));
    IF @g87205435_valid<>1 BEGIN THROW 50030,'host relevance projection Job cannot begin terminal',1; END;
 g87205435_continue:
 FETCH NEXT FROM g87205435_rows INTO @g87205435_new_job_type,@g87205435_new_state;
 END;
 CLOSE g87205435_rows;
 DEALLOCATE g87205435_rows;

INSERT INTO jobs ([id],[job_type],[job_type_key],[state],[payload_json],[created_at],[updated_at]) SELECT [id],[job_type],[job_type_key],[state],[payload_json],[created_at],[updated_at] FROM inserted;
END
/
CREATE TRIGGER jobs_before_update ON jobs INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- memory_job_guard_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g62a72509_new_id nvarchar(36);
 DECLARE @g62a72509_new_job_type nvarchar(max);
 DECLARE @g62a72509_new_payload_json nvarchar(max);
 DECLARE @g62a72509_new_state nvarchar(9);
 DECLARE @g62a72509_old_id nvarchar(36);
 DECLARE @g62a72509_old_job_type nvarchar(max);
 DECLARE @g62a72509_old_payload_json nvarchar(max);
 DECLARE @g62a72509_old_state nvarchar(9);
 DECLARE @g62a72509_present BIGINT;
 DECLARE @g62a72509_invalidated BIGINT;
 DECLARE g62a72509_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[id],i.[job_type],i.[payload_json],i.[state],d.[id],d.[job_type],d.[payload_json],d.[state] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id]);
 OPEN g62a72509_rows;
 FETCH NEXT FROM g62a72509_rows INTO @g62a72509_new_id,@g62a72509_new_job_type,@g62a72509_new_payload_json,@g62a72509_new_state,@g62a72509_old_id,@g62a72509_old_job_type,@g62a72509_old_payload_json,@g62a72509_old_state;
 WHILE @@FETCH_STATUS=0 BEGIN



    IF 1=1 AND NOT (NOT ((CONVERT(varbinary(max),@g62a72509_new_id)=CONVERT(varbinary(max),@g62a72509_old_id) OR (@g62a72509_new_id IS NULL AND @g62a72509_old_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g62a72509_new_job_type)=CONVERT(varbinary(max),@g62a72509_old_job_type) OR (@g62a72509_new_job_type IS NULL AND @g62a72509_old_job_type IS NULL))) OR NOT ((CONVERT(varbinary(max),@g62a72509_new_payload_json)=CONVERT(varbinary(max),@g62a72509_old_payload_json) OR (@g62a72509_new_payload_json IS NULL AND @g62a72509_old_payload_json IS NULL))) OR NOT ((CONVERT(varbinary(max),@g62a72509_new_state)=CONVERT(varbinary(max),@g62a72509_old_state) OR (@g62a72509_new_state IS NULL AND @g62a72509_old_state IS NULL)))) BEGIN GOTO g62a72509_continue; END;
    IF 1=1 BEGIN
        SELECT @g62a72509_present=COUNT(*) FROM memory_revectorization_job_authorizations WHERE job_id=@g62a72509_old_id;
        IF @g62a72509_present>0 AND (@g62a72509_new_id<>@g62a72509_old_id OR (CASE WHEN CONVERT(varbinary(max),@g62a72509_new_job_type)=CONVERT(varbinary(max),@g62a72509_old_job_type) THEN 0 WHEN @g62a72509_new_job_type IS NULL OR @g62a72509_old_job_type IS NULL THEN NULL ELSE 1 END)<>0
                OR (CASE WHEN CONVERT(varbinary(max),@g62a72509_new_payload_json)=CONVERT(varbinary(max),@g62a72509_old_payload_json) THEN 0 WHEN @g62a72509_new_payload_json IS NULL OR @g62a72509_old_payload_json IS NULL THEN NULL ELSE 1 END)<>0) BEGIN
            THROW 50028,'Authorized Memory Job identity is immutable',1;
        END;
    END;
    IF @g62a72509_new_state IN ('completed','failed','cancelled') BEGIN
        IF 1=0 AND (CASE WHEN CONVERT(varbinary(max),@g62a72509_new_job_type)=CONVERT(varbinary(max),N'memory.revectorize.v1') THEN 0 WHEN @g62a72509_new_job_type IS NULL OR 'memory.revectorize.v1' IS NULL THEN NULL ELSE 1 END)=0 BEGIN
            THROW 50028,'Memory Job cannot begin terminal',1;
        END ELSE IF 1=1 AND ((CASE WHEN CONVERT(varbinary(max),@g62a72509_old_job_type)=CONVERT(varbinary(max),N'memory.revectorize.v1') THEN 0 WHEN @g62a72509_old_job_type IS NULL OR 'memory.revectorize.v1' IS NULL THEN NULL ELSE 1 END)=0
                OR (CASE WHEN CONVERT(varbinary(max),@g62a72509_new_job_type)=CONVERT(varbinary(max),N'memory.revectorize.v1') THEN 0 WHEN @g62a72509_new_job_type IS NULL OR 'memory.revectorize.v1' IS NULL THEN NULL ELSE 1 END)=0) BEGIN
            SELECT @g62a72509_invalidated=COUNT(*) FROM memory_revectorization_job_authorizations WHERE job_id=@g62a72509_old_id AND state='invalidated';
            IF @g62a72509_invalidated<>1 BEGIN THROW 50028,'Memory authorization must be invalidated first',1; END;
        END;
    END;
 g62a72509_continue:
 FETCH NEXT FROM g62a72509_rows INTO @g62a72509_new_id,@g62a72509_new_job_type,@g62a72509_new_payload_json,@g62a72509_new_state,@g62a72509_old_id,@g62a72509_old_job_type,@g62a72509_old_payload_json,@g62a72509_old_state;
 END;
 CLOSE g62a72509_rows;
 DEALLOCATE g62a72509_rows;

 SET NOCOUNT ON;
-- jobs_relevance_projection_identity_guard
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g5aac19d6_new_id nvarchar(36);
 DECLARE @g5aac19d6_new_job_type nvarchar(max);
 DECLARE @g5aac19d6_new_payload_json nvarchar(max);
 DECLARE @g5aac19d6_old_id nvarchar(36);
 DECLARE @g5aac19d6_old_job_type nvarchar(max);
 DECLARE @g5aac19d6_old_payload_json nvarchar(max);
 DECLARE @g5aac19d6_valid BIGINT;
 DECLARE g5aac19d6_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[id],i.[job_type],i.[payload_json],d.[id],d.[job_type],d.[payload_json] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id]);
 OPEN g5aac19d6_rows;
 FETCH NEXT FROM g5aac19d6_rows INTO @g5aac19d6_new_id,@g5aac19d6_new_job_type,@g5aac19d6_new_payload_json,@g5aac19d6_old_id,@g5aac19d6_old_job_type,@g5aac19d6_old_payload_json;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND NOT (NOT ((CONVERT(varbinary(max),@g5aac19d6_new_id)=CONVERT(varbinary(max),@g5aac19d6_old_id) OR (@g5aac19d6_new_id IS NULL AND @g5aac19d6_old_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g5aac19d6_new_job_type)=CONVERT(varbinary(max),@g5aac19d6_old_job_type) OR (@g5aac19d6_new_job_type IS NULL AND @g5aac19d6_old_job_type IS NULL))) OR NOT ((CONVERT(varbinary(max),@g5aac19d6_new_payload_json)=CONVERT(varbinary(max),@g5aac19d6_old_payload_json) OR (@g5aac19d6_new_payload_json IS NULL AND @g5aac19d6_old_payload_json IS NULL)))) BEGIN GOTO g5aac19d6_continue; END;
    SELECT @g5aac19d6_valid=COUNT(*) WHERE
        NOT ((EXISTS ( SELECT 1 FROM relevance_host_projection_coordination WHERE job_id = @g5aac19d6_old_id )));
    IF @g5aac19d6_valid<>1 BEGIN THROW 50030,'authorized host relevance projection Job identity is immutable',1; END;
 g5aac19d6_continue:
 FETCH NEXT FROM g5aac19d6_rows INTO @g5aac19d6_new_id,@g5aac19d6_new_job_type,@g5aac19d6_new_payload_json,@g5aac19d6_old_id,@g5aac19d6_old_job_type,@g5aac19d6_old_payload_json;
 END;
 CLOSE g5aac19d6_rows;
 DEALLOCATE g5aac19d6_rows;
-- jobs_relevance_projection_terminal_guard
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @gf280dc69_new_job_type nvarchar(max);
 DECLARE @gf280dc69_new_state nvarchar(9);
 DECLARE @gf280dc69_old_id nvarchar(36);
 DECLARE @gf280dc69_old_job_type nvarchar(max);
 DECLARE @gf280dc69_old_state nvarchar(9);
 DECLARE @gf280dc69_valid BIGINT;
 DECLARE gf280dc69_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[job_type],i.[state],d.[id],d.[job_type],d.[state] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[id])=CONVERT(varbinary(max),d.[id]);
 OPEN gf280dc69_rows;
 FETCH NEXT FROM gf280dc69_rows INTO @gf280dc69_new_job_type,@gf280dc69_new_state,@gf280dc69_old_id,@gf280dc69_old_job_type,@gf280dc69_old_state;
 WHILE @@FETCH_STATUS=0 BEGIN


    
IF NOT ((CONVERT(varbinary(max),@gf280dc69_new_state)=CONVERT(varbinary(max),@gf280dc69_old_state) OR (@gf280dc69_new_state IS NULL AND @gf280dc69_old_state IS NULL))) BEGIN
SELECT @gf280dc69_valid=COUNT(*) WHERE
        NOT ((((CASE WHEN CONVERT(varbinary(max),@gf280dc69_old_job_type)=CONVERT(varbinary(max),N'relevance.projection.host_local.v1') THEN 0 WHEN @gf280dc69_old_job_type IS NULL OR 'relevance.projection.host_local.v1' IS NULL THEN NULL ELSE 1 END)=0 OR
        (CASE WHEN CONVERT(varbinary(max),@gf280dc69_new_job_type)=CONVERT(varbinary(max),N'relevance.projection.host_local.v1') THEN 0 WHEN @gf280dc69_new_job_type IS NULL OR 'relevance.projection.host_local.v1' IS NULL THEN NULL ELSE 1 END)=0) AND @gf280dc69_new_state IN ( 'completed' ,
        'failed' , 'cancelled' ) AND NOT ( (@gf280dc69_new_state = 'completed' AND EXISTS ( SELECT 1 FROM
        relevance_host_projection_coordination WHERE job_id = @gf280dc69_old_id AND promoted_at IS NOT NULL )) OR (@gf280dc69_new_state
        IN ( 'failed' , 'cancelled' ) AND EXISTS ( SELECT 1 FROM relevance_host_projection_coordination WHERE
        job_id = @gf280dc69_old_id AND lifecycle_state = 'invalidated' )) OR (@gf280dc69_new_state = 'failed' AND EXISTS ( SELECT 1
        FROM relevance_host_projection_abandonments WHERE job_id = @gf280dc69_old_id )) )));
    IF @gf280dc69_valid<>1 BEGIN THROW 50030,'host relevance projection coordination must terminalize first',1; END;
END;
 gf280dc69_continue:
 FETCH NEXT FROM gf280dc69_rows INTO @gf280dc69_new_job_type,@gf280dc69_new_state,@gf280dc69_old_id,@gf280dc69_old_job_type,@gf280dc69_old_state;
 END;
 CLOSE gf280dc69_rows;
 DEALLOCATE gf280dc69_rows;

UPDATE target SET [job_type]=i.[job_type],[job_type_key]=i.[job_type_key],[state]=i.[state],[payload_json]=i.[payload_json],[created_at]=i.[created_at],[updated_at]=i.[updated_at] FROM jobs target JOIN inserted i ON CONVERT(varbinary(max),target.[id])=CONVERT(varbinary(max),i.[id]);
END
/
CREATE TRIGGER managed_migration_steps_before_delete ON managed_migration_steps INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- managed_steps_immutable_del
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
THROW 50033,'Managed migration history is append only',1;
DELETE target FROM managed_migration_steps target JOIN deleted d ON CONVERT(varbinary(max),target.[revision])=CONVERT(varbinary(max),d.[revision]);
END
/
CREATE TRIGGER managed_migration_steps_before_update ON managed_migration_steps INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- managed_steps_immutable_upd
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50033,'Managed migration history is append only',1;
UPDATE target SET [step_id]=i.[step_id],[checksum]=i.[checksum],[outcome]=i.[outcome] FROM managed_migration_steps target JOIN inserted i ON CONVERT(varbinary(max),target.[revision])=CONVERT(varbinary(max),i.[revision]);
END
/
CREATE TRIGGER managed_namespace_history_before_delete ON managed_namespace_history INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- managed_history_immutable_del
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
THROW 50033,'Managed namespace history is append only',1;
DELETE target FROM managed_namespace_history target JOIN deleted d ON CONVERT(varbinary(max),target.[revision])=CONVERT(varbinary(max),d.[revision]);
END
/
CREATE TRIGGER managed_namespace_history_before_update ON managed_namespace_history INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- managed_history_immutable_upd
 SET NOCOUNT ON;
 IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
THROW 50033,'Managed namespace history is append only',1;
UPDATE target SET [store_id]=i.[store_id],[history_id]=i.[history_id],[generation]=i.[generation],[phase]=i.[phase],[schema_checksum]=i.[schema_checksum] FROM managed_namespace_history target JOIN inserted i ON CONVERT(varbinary(max),target.[revision])=CONVERT(varbinary(max),i.[revision]);
END
/
CREATE TRIGGER relation_participants_before_insert ON relation_participants INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- relation_participant_brane_ins
 SET NOCOUNT ON;
DECLARE @ga94e2841_new_target_id nvarchar(512);
 DECLARE @ga94e2841_new_target_type nvarchar(24);
 DECLARE @ga94e2841_present BIGINT;
 DECLARE ga94e2841_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[target_id],i.[target_type] FROM inserted i;
 OPEN ga94e2841_rows;
 FETCH NEXT FROM ga94e2841_rows INTO @ga94e2841_new_target_id,@ga94e2841_new_target_type;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF @ga94e2841_new_target_type = 'brane' BEGIN
        SELECT @ga94e2841_present=COUNT(*) FROM branes WHERE id = @ga94e2841_new_target_id;
        IF @ga94e2841_present != 1 BEGIN
            THROW 50003,'Brane participant target is unavailable',1;
        END;
    END;
 ga94e2841_continue:
 FETCH NEXT FROM ga94e2841_rows INTO @ga94e2841_new_target_id,@ga94e2841_new_target_type;
 END;
 CLOSE ga94e2841_rows;
 DEALLOCATE ga94e2841_rows;
INSERT INTO relation_participants ([relation_id],[position],[role],[target_type],[target_id]) SELECT [relation_id],[position],[role],[target_type],[target_id] FROM inserted;
END
/
CREATE TRIGGER relation_participants_before_update ON relation_participants INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- relation_participant_brane_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[relation_id])=CONVERT(varbinary(max),d.[relation_id]) AND CONVERT(varbinary(max),i.[position])=CONVERT(varbinary(max),d.[position])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g7443991a_new_target_id nvarchar(512);
 DECLARE @g7443991a_new_target_type nvarchar(24);
 DECLARE @g7443991a_present BIGINT;
 DECLARE g7443991a_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[target_id],i.[target_type] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[relation_id])=CONVERT(varbinary(max),d.[relation_id]) AND CONVERT(varbinary(max),i.[position])=CONVERT(varbinary(max),d.[position]);
 OPEN g7443991a_rows;
 FETCH NEXT FROM g7443991a_rows INTO @g7443991a_new_target_id,@g7443991a_new_target_type;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF @g7443991a_new_target_type = 'brane' BEGIN
        SELECT @g7443991a_present=COUNT(*) FROM branes WHERE id = @g7443991a_new_target_id;
        IF @g7443991a_present != 1 BEGIN
            THROW 50003,'Brane participant target is unavailable',1;
        END;
    END;
 g7443991a_continue:
 FETCH NEXT FROM g7443991a_rows INTO @g7443991a_new_target_id,@g7443991a_new_target_type;
 END;
 CLOSE g7443991a_rows;
 DEALLOCATE g7443991a_rows;
UPDATE target SET [role]=i.[role],[target_type]=i.[target_type],[target_id]=i.[target_id] FROM relation_participants target JOIN inserted i ON CONVERT(varbinary(max),target.[relation_id])=CONVERT(varbinary(max),i.[relation_id]) AND CONVERT(varbinary(max),target.[position])=CONVERT(varbinary(max),i.[position]);
END
/
