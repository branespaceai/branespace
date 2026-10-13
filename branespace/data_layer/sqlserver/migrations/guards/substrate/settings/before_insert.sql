CREATE TRIGGER settings_before_insert ON settings INSTEAD OF INSERT AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- memory_cutover_settings_guard_ins
 SET NOCOUNT ON;
DECLARE @g0e965e48_new_scope_id nvarchar(max);
 DECLARE @g0e965e48_new_scope_type nvarchar(max);
 DECLARE @g0e965e48_new_setting_key nvarchar(max);
 DECLARE @g0e965e48_new_value_json nvarchar(max);
 DECLARE @g0e965e48_reserved_count BIGINT;
 DECLARE g0e965e48_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[scope_id],i.[scope_type],i.[setting_key],i.[value_json] FROM inserted i;
 OPEN g0e965e48_rows;
 FETCH NEXT FROM g0e965e48_rows INTO @g0e965e48_new_scope_id,@g0e965e48_new_scope_type,@g0e965e48_new_setting_key,@g0e965e48_new_value_json;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=0 AND NOT (NOT ((CONVERT(varbinary(max),@g0e965e48_new_scope_type)=CONVERT(varbinary(max),@g0e965e48_new_scope_type) OR (@g0e965e48_new_scope_type IS NULL AND @g0e965e48_new_scope_type IS NULL))) OR NOT ((CONVERT(varbinary(max),@g0e965e48_new_scope_id)=CONVERT(varbinary(max),@g0e965e48_new_scope_id) OR (@g0e965e48_new_scope_id IS NULL AND @g0e965e48_new_scope_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g0e965e48_new_setting_key)=CONVERT(varbinary(max),@g0e965e48_new_setting_key) OR (@g0e965e48_new_setting_key IS NULL AND @g0e965e48_new_setting_key IS NULL))) OR NOT ((CONVERT(varbinary(max),@g0e965e48_new_value_json)=CONVERT(varbinary(max),@g0e965e48_new_value_json) OR (@g0e965e48_new_value_json IS NULL AND @g0e965e48_new_value_json IS NULL)))) BEGIN GOTO g0e965e48_continue; END;
    IF 1=0 OR 1=0 BEGIN
        IF (CASE WHEN CONVERT(varbinary(max),@g0e965e48_new_scope_type)=CONVERT(varbinary(max),N'plugin') THEN 0 WHEN @g0e965e48_new_scope_type IS NULL OR 'plugin' IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),@g0e965e48_new_setting_key)=CONVERT(varbinary(max),N'kernel.plugin_settings.document.v1') THEN 0 WHEN @g0e965e48_new_setting_key IS NULL OR 'kernel.plugin_settings.document.v1' IS NULL THEN NULL ELSE 1 END)=0 BEGIN
            SELECT @g0e965e48_reserved_count=COUNT(*) FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND (CASE WHEN CONVERT(varbinary(max),provider_plugin_id)=CONVERT(varbinary(max),@g0e965e48_new_scope_id) THEN 0 WHEN provider_plugin_id IS NULL OR @g0e965e48_new_scope_id IS NULL THEN NULL ELSE 1 END)=0;
            IF @g0e965e48_reserved_count>0 BEGIN THROW 50028,'Memory cutover reserves plugin settings',1; END;
        END;
    END;
    IF 1=0 OR 1=1 BEGIN
        IF (CASE WHEN CONVERT(varbinary(max),@g0e965e48_new_scope_type)=CONVERT(varbinary(max),N'plugin') THEN 0 WHEN @g0e965e48_new_scope_type IS NULL OR 'plugin' IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),@g0e965e48_new_setting_key)=CONVERT(varbinary(max),N'kernel.plugin_settings.document.v1') THEN 0 WHEN @g0e965e48_new_setting_key IS NULL OR 'kernel.plugin_settings.document.v1' IS NULL THEN NULL ELSE 1 END)=0 BEGIN
            SELECT @g0e965e48_reserved_count=COUNT(*) FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND (CASE WHEN CONVERT(varbinary(max),provider_plugin_id)=CONVERT(varbinary(max),@g0e965e48_new_scope_id) THEN 0 WHEN provider_plugin_id IS NULL OR @g0e965e48_new_scope_id IS NULL THEN NULL ELSE 1 END)=0;
            IF @g0e965e48_reserved_count>0 BEGIN THROW 50028,'Memory cutover reserves plugin settings',1; END;
        END;
    END;
 g0e965e48_continue:
 FETCH NEXT FROM g0e965e48_rows INTO @g0e965e48_new_scope_id,@g0e965e48_new_scope_type,@g0e965e48_new_setting_key,@g0e965e48_new_value_json;
 END;
 CLOSE g0e965e48_rows;
 DEALLOCATE g0e965e48_rows;
INSERT INTO settings ([coordinate_key],[scope_key],[document_key],[scope_type],[scope_id],[setting_key],[value_json],[created_at],[updated_at]) SELECT [coordinate_key],[scope_key],[document_key],[scope_type],[scope_id],[setting_key],[value_json],[created_at],[updated_at] FROM inserted;
END
/
