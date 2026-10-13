CREATE TRIGGER settings_before_update ON settings INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- memory_cutover_settings_guard_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[coordinate_key])=CONVERT(varbinary(max),d.[coordinate_key])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g0a67cce1_new_scope_id nvarchar(max);
 DECLARE @g0a67cce1_new_scope_type nvarchar(max);
 DECLARE @g0a67cce1_new_setting_key nvarchar(max);
 DECLARE @g0a67cce1_new_value_json nvarchar(max);
 DECLARE @g0a67cce1_old_scope_id nvarchar(max);
 DECLARE @g0a67cce1_old_scope_type nvarchar(max);
 DECLARE @g0a67cce1_old_setting_key nvarchar(max);
 DECLARE @g0a67cce1_old_value_json nvarchar(max);
 DECLARE @g0a67cce1_reserved_count BIGINT;
 DECLARE g0a67cce1_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[scope_id],i.[scope_type],i.[setting_key],i.[value_json],d.[scope_id],d.[scope_type],d.[setting_key],d.[value_json] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[coordinate_key])=CONVERT(varbinary(max),d.[coordinate_key]);
 OPEN g0a67cce1_rows;
 FETCH NEXT FROM g0a67cce1_rows INTO @g0a67cce1_new_scope_id,@g0a67cce1_new_scope_type,@g0a67cce1_new_setting_key,@g0a67cce1_new_value_json,@g0a67cce1_old_scope_id,@g0a67cce1_old_scope_type,@g0a67cce1_old_setting_key,@g0a67cce1_old_value_json;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND NOT (NOT ((CONVERT(varbinary(max),@g0a67cce1_new_scope_type)=CONVERT(varbinary(max),@g0a67cce1_old_scope_type) OR (@g0a67cce1_new_scope_type IS NULL AND @g0a67cce1_old_scope_type IS NULL))) OR NOT ((CONVERT(varbinary(max),@g0a67cce1_new_scope_id)=CONVERT(varbinary(max),@g0a67cce1_old_scope_id) OR (@g0a67cce1_new_scope_id IS NULL AND @g0a67cce1_old_scope_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g0a67cce1_new_setting_key)=CONVERT(varbinary(max),@g0a67cce1_old_setting_key) OR (@g0a67cce1_new_setting_key IS NULL AND @g0a67cce1_old_setting_key IS NULL))) OR NOT ((CONVERT(varbinary(max),@g0a67cce1_new_value_json)=CONVERT(varbinary(max),@g0a67cce1_old_value_json) OR (@g0a67cce1_new_value_json IS NULL AND @g0a67cce1_old_value_json IS NULL)))) BEGIN GOTO g0a67cce1_continue; END;
    IF 1=1 OR 1=0 BEGIN
        IF (CASE WHEN CONVERT(varbinary(max),@g0a67cce1_old_scope_type)=CONVERT(varbinary(max),N'plugin') THEN 0 WHEN @g0a67cce1_old_scope_type IS NULL OR 'plugin' IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),@g0a67cce1_old_setting_key)=CONVERT(varbinary(max),N'kernel.plugin_settings.document.v1') THEN 0 WHEN @g0a67cce1_old_setting_key IS NULL OR 'kernel.plugin_settings.document.v1' IS NULL THEN NULL ELSE 1 END)=0 BEGIN
            SELECT @g0a67cce1_reserved_count=COUNT(*) FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND (CASE WHEN CONVERT(varbinary(max),provider_plugin_id)=CONVERT(varbinary(max),@g0a67cce1_old_scope_id) THEN 0 WHEN provider_plugin_id IS NULL OR @g0a67cce1_old_scope_id IS NULL THEN NULL ELSE 1 END)=0;
            IF @g0a67cce1_reserved_count>0 BEGIN THROW 50028,'Memory cutover reserves plugin settings',1; END;
        END;
    END;
    IF 1=1 OR 1=0 BEGIN
        IF (CASE WHEN CONVERT(varbinary(max),@g0a67cce1_new_scope_type)=CONVERT(varbinary(max),N'plugin') THEN 0 WHEN @g0a67cce1_new_scope_type IS NULL OR 'plugin' IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),@g0a67cce1_new_setting_key)=CONVERT(varbinary(max),N'kernel.plugin_settings.document.v1') THEN 0 WHEN @g0a67cce1_new_setting_key IS NULL OR 'kernel.plugin_settings.document.v1' IS NULL THEN NULL ELSE 1 END)=0 BEGIN
            SELECT @g0a67cce1_reserved_count=COUNT(*) FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND (CASE WHEN CONVERT(varbinary(max),provider_plugin_id)=CONVERT(varbinary(max),@g0a67cce1_new_scope_id) THEN 0 WHEN provider_plugin_id IS NULL OR @g0a67cce1_new_scope_id IS NULL THEN NULL ELSE 1 END)=0;
            IF @g0a67cce1_reserved_count>0 BEGIN THROW 50028,'Memory cutover reserves plugin settings',1; END;
        END;
    END;
 g0a67cce1_continue:
 FETCH NEXT FROM g0a67cce1_rows INTO @g0a67cce1_new_scope_id,@g0a67cce1_new_scope_type,@g0a67cce1_new_setting_key,@g0a67cce1_new_value_json,@g0a67cce1_old_scope_id,@g0a67cce1_old_scope_type,@g0a67cce1_old_setting_key,@g0a67cce1_old_value_json;
 END;
 CLOSE g0a67cce1_rows;
 DEALLOCATE g0a67cce1_rows;
UPDATE target SET [scope_key]=i.[scope_key],[document_key]=i.[document_key],[scope_type]=i.[scope_type],[scope_id]=i.[scope_id],[setting_key]=i.[setting_key],[value_json]=i.[value_json],[created_at]=i.[created_at],[updated_at]=i.[updated_at] FROM settings target JOIN inserted i ON CONVERT(varbinary(max),target.[coordinate_key])=CONVERT(varbinary(max),i.[coordinate_key]);
END
/
