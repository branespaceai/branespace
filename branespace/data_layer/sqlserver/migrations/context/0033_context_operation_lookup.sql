-- The existing pure full-scalar decoder must be schema-bound for indexed expressions.
CREATE OR ALTER FUNCTION [__core__].core_json_scalar(
    @document nvarchar(max), @parent nvarchar(4000), @key nvarchar(4000),
    @types varchar(11)
) RETURNS nvarchar(max) WITH SCHEMABINDING AS
BEGIN
    IF ISJSON(@document,VALUE)<>1 RETURN NULL;
    IF @parent IS NULL
        RETURN (SELECT [value] FROM OPENJSON(CONCAT(N'[',@document,N']'))
            WHERE CHARINDEX(','+CONVERT(varchar(1),[type])+',',','+@types+',')>0);
    RETURN (SELECT [value] FROM OPENJSON(@document,@parent)
        WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),@key)
        AND CHARINDEX(','+CONVERT(varchar(1),[type])+',',','+@types+',')>0);
END
/
-- Private exact full-selector coordinate; full binary predicates remain mandatory.
CREATE FUNCTION [__core__].core_context_operation_coordinate(
    @conversation nvarchar(max), @provider nvarchar(max), @connection nvarchar(max), @model nvarchar(max), @revision nvarchar(max), @compactor nvarchar(max), @compaction_revision nvarchar(max), @profile nvarchar(max)
) RETURNS binary(64) WITH SCHEMABINDING AS
BEGIN
    IF @conversation IS NULL OR @provider IS NULL OR @model IS NULL OR @revision IS NULL OR @compactor IS NULL OR @profile IS NULL RETURN NULL;
    RETURN CONVERT(binary(64),
        [__core__].core_scoped_grant_coordinate(@conversation,@provider,CASE WHEN @connection IS NULL THEN N'N' ELSE CAST(N'S' AS nvarchar(max))+@connection END,@model,@revision)+
        [__core__].core_scoped_grant_coordinate(@compactor,CASE WHEN @compaction_revision IS NULL THEN N'N' ELSE CAST(N'S' AS nvarchar(max))+@compaction_revision END,@profile,N'context.operation',N'v1')
    );
END
/
ALTER TABLE events ADD context_operation_key AS (
    CASE WHEN event_type=N'kernel.context.operation.started' THEN
        [__core__].core_context_operation_coordinate([__core__].core_json_scalar(payload_json,N'$',N'conversation_id',N'1'),[__core__].core_json_scalar(payload_json,N'$.model_target',N'provider_id',N'1'),[__core__].core_json_scalar(payload_json,N'$.model_target',N'connection_id',N'1'),[__core__].core_json_scalar(payload_json,N'$.model_target',N'model_id',N'1'),[__core__].core_json_scalar(payload_json,N'$.model_target',N'revision',N'1'),[__core__].core_json_scalar(payload_json,N'$',N'compaction_provider_id',N'1'),[__core__].core_json_scalar(payload_json,N'$',N'compaction_revision',N'1'),[__core__].core_json_scalar(payload_json,N'$',N'profile_revision',N'1'))
    END
) PERSISTED
/
CREATE INDEX events_context_operation_binding ON events(context_operation_key,sequence DESC)
/
