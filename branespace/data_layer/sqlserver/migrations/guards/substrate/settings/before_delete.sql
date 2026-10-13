CREATE TRIGGER settings_before_delete ON settings INSTEAD OF DELETE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- memory_cutover_settings_guard_del
 SET NOCOUNT ON;
DECLARE @gec4922a8_old_scope_id nvarchar(max);
 DECLARE @gec4922a8_old_scope_type nvarchar(max);
 DECLARE @gec4922a8_old_setting_key nvarchar(max);
 DECLARE @gec4922a8_old_value_json nvarchar(max);
 DECLARE @gec4922a8_reserved_count BIGINT;
 DECLARE gec4922a8_rows CURSOR LOCAL FAST_FORWARD FOR SELECT d.[scope_id],d.[scope_type],d.[setting_key],d.[value_json] FROM deleted d;
 OPEN gec4922a8_rows;
 FETCH NEXT FROM gec4922a8_rows INTO @gec4922a8_old_scope_id,@gec4922a8_old_scope_type,@gec4922a8_old_setting_key,@gec4922a8_old_value_json;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=0 AND NOT (NOT ((CONVERT(varbinary(max),@gec4922a8_old_scope_type)=CONVERT(varbinary(max),@gec4922a8_old_scope_type) OR (@gec4922a8_old_scope_type IS NULL AND @gec4922a8_old_scope_type IS NULL))) OR NOT ((CONVERT(varbinary(max),@gec4922a8_old_scope_id)=CONVERT(varbinary(max),@gec4922a8_old_scope_id) OR (@gec4922a8_old_scope_id IS NULL AND @gec4922a8_old_scope_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@gec4922a8_old_setting_key)=CONVERT(varbinary(max),@gec4922a8_old_setting_key) OR (@gec4922a8_old_setting_key IS NULL AND @gec4922a8_old_setting_key IS NULL))) OR NOT ((CONVERT(varbinary(max),@gec4922a8_old_value_json)=CONVERT(varbinary(max),@gec4922a8_old_value_json) OR (@gec4922a8_old_value_json IS NULL AND @gec4922a8_old_value_json IS NULL)))) BEGIN GOTO gec4922a8_continue; END;
    IF 1=0 OR 1=1 BEGIN
        IF (CASE WHEN CONVERT(varbinary(max),@gec4922a8_old_scope_type)=CONVERT(varbinary(max),N'plugin') THEN 0 WHEN @gec4922a8_old_scope_type IS NULL OR 'plugin' IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),@gec4922a8_old_setting_key)=CONVERT(varbinary(max),N'kernel.plugin_settings.document.v1') THEN 0 WHEN @gec4922a8_old_setting_key IS NULL OR 'kernel.plugin_settings.document.v1' IS NULL THEN NULL ELSE 1 END)=0 BEGIN
            SELECT @gec4922a8_reserved_count=COUNT(*) FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND (CASE WHEN CONVERT(varbinary(max),provider_plugin_id)=CONVERT(varbinary(max),@gec4922a8_old_scope_id) THEN 0 WHEN provider_plugin_id IS NULL OR @gec4922a8_old_scope_id IS NULL THEN NULL ELSE 1 END)=0;
            IF @gec4922a8_reserved_count>0 BEGIN THROW 50028,'Memory cutover reserves plugin settings',1; END;
        END;
    END;
    IF 1=0 OR 1=0 BEGIN
        IF (CASE WHEN CONVERT(varbinary(max),@gec4922a8_old_scope_type)=CONVERT(varbinary(max),N'plugin') THEN 0 WHEN @gec4922a8_old_scope_type IS NULL OR 'plugin' IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),@gec4922a8_old_setting_key)=CONVERT(varbinary(max),N'kernel.plugin_settings.document.v1') THEN 0 WHEN @gec4922a8_old_setting_key IS NULL OR 'kernel.plugin_settings.document.v1' IS NULL THEN NULL ELSE 1 END)=0 BEGIN
            SELECT @gec4922a8_reserved_count=COUNT(*) FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND (CASE WHEN CONVERT(varbinary(max),provider_plugin_id)=CONVERT(varbinary(max),@gec4922a8_old_scope_id) THEN 0 WHEN provider_plugin_id IS NULL OR @gec4922a8_old_scope_id IS NULL THEN NULL ELSE 1 END)=0;
            IF @gec4922a8_reserved_count>0 BEGIN THROW 50028,'Memory cutover reserves plugin settings',1; END;
        END;
    END;
 gec4922a8_continue:
 FETCH NEXT FROM gec4922a8_rows INTO @gec4922a8_old_scope_id,@gec4922a8_old_scope_type,@gec4922a8_old_setting_key,@gec4922a8_old_value_json;
 END;
 CLOSE gec4922a8_rows;
 DEALLOCATE gec4922a8_rows;
DELETE target FROM settings target JOIN deleted d ON CONVERT(varbinary(max),target.[coordinate_key])=CONVERT(varbinary(max),d.[coordinate_key]);
END
/
