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
