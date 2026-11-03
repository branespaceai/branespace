-- Physical guard revision 1. Canonical preparation rows/events remain unchanged.
-- The adapter first validates complete predecessor receipts, catalogs and grants
-- under exclusive maintenance. This transaction rechecks every exact native
-- definition before replacing only its XACT_ABORT token. A lost acknowledgement
-- retains the ordinary started migration receipt and requires explicit repair.
-- Preserve the operator session's receipt rowcount and transaction settings.
-- ANSI_NULLS and QUOTED_IDENTIFIER already come from its fixed native profile.
DECLARE @original_options int=@@OPTIONS;
SET NOCOUNT ON;
SET XACT_ABORT ON;
DECLARE @name nvarchar(128), @table nvarchar(128), @definition nvarchar(max),
        @expected nvarchar(71), @normalized nvarchar(max), @successor nvarchar(max),
        @command nvarchar(max), @actual nvarchar(max);
DECLARE @physical nvarchar(260)=QUOTENAME(SCHEMA_NAME())+N'.';
DECLARE @canonical nvarchar(260)=N'['+N'__core__'+N'].';
DECLARE @old nvarchar(100)=N' AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; ';
DECLARE @new nvarchar(100)=N' AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; ';
BEGIN TRY
    BEGIN TRANSACTION;
    IF EXISTS(SELECT 1 FROM plugin_record_field_layouts WHERE completion_event_id IS NULL)
       OR EXISTS(SELECT 1 FROM plugin_record_schema_preparations WHERE completion_event_id IS NULL)
       OR (SELECT COUNT_BIG(*) FROM plugin_record_field_objects WHERE object_kind='trigger')<>
          (SELECT COUNT_BIG(*) FROM plugin_record_field_objects o
           JOIN sys.triggers g ON g.name COLLATE Latin1_General_100_BIN2_UTF8=o.object_name AND OBJECT_SCHEMA_NAME(g.object_id)=SCHEMA_NAME()
           JOIN sys.tables t ON t.object_id=g.parent_id
           JOIN sys.sql_modules m ON m.object_id=g.object_id
           WHERE o.object_kind='trigger' AND g.is_disabled=0 AND g.is_instead_of_trigger=0
             AND m.uses_ansi_nulls=1 AND m.uses_quoted_identifier=1
             AND m.is_schema_bound=0 AND m.execute_as_principal_id IS NULL)
        THROW 50071,'Native record guard inventory is unsettled',1;
    DECLARE guards CURSOR LOCAL FAST_FORWARD FOR
        SELECT o.object_name,t.name,m.definition,o.definition_digest
        FROM plugin_record_field_objects o
        JOIN plugin_record_field_layouts l ON l.layout_digest=o.layout_digest
        JOIN sys.triggers g ON g.name COLLATE Latin1_General_100_BIN2_UTF8=o.object_name AND OBJECT_SCHEMA_NAME(g.object_id)=SCHEMA_NAME()
        JOIN sys.tables t ON t.object_id=g.parent_id
        JOIN sys.sql_modules m ON m.object_id=g.object_id
        WHERE o.object_kind='trigger' AND l.completion_event_id IS NOT NULL
        ORDER BY o.object_name;
    OPEN guards;
    FETCH NEXT FROM guards INTO @name,@table,@definition,@expected;
    WHILE @@FETCH_STATUS=0
    BEGIN
        SET @normalized=REPLACE(@definition,@physical,@canonical);
        IF @name<>@table+N'_g' OR @definition IS NULL
           OR CHARINDEX(@old,@normalized)=0
           OR CHARINDEX(@old,@normalized,CHARINDEX(@old,@normalized)+1)<>0
           OR CHARINDEX(@new,@normalized)<>0
           OR N'sha256:'+LOWER(CONVERT(varchar(64),HASHBYTES('SHA2_256',
               CONVERT(varchar(max),@normalized COLLATE Latin1_General_100_BIN2_UTF8)),2))<>@expected
            THROW 50071,'Native record guard predecessor differs',1;
        SET @successor=REPLACE(@definition,@old,@new);
        SET @command=N'DROP TRIGGER '+@physical+QUOTENAME(@name);
        EXEC sys.sp_executesql @command;
        EXEC sys.sp_executesql @successor;
        SELECT @actual=m.definition FROM sys.sql_modules m
        JOIN sys.triggers g ON g.object_id=m.object_id
        WHERE g.name COLLATE Latin1_General_100_BIN2_UTF8=@name AND OBJECT_SCHEMA_NAME(g.object_id)=SCHEMA_NAME()
          AND g.parent_id=OBJECT_ID(@physical+QUOTENAME(@table))
          AND g.is_disabled=0 AND g.is_instead_of_trigger=0
          AND m.uses_ansi_nulls=1 AND m.uses_quoted_identifier=1
          AND m.is_schema_bound=0 AND m.execute_as_principal_id IS NULL;
        IF @actual IS NULL OR DATALENGTH(@actual)<>DATALENGTH(@successor)
           OR CONVERT(varbinary(max),@actual)<>CONVERT(varbinary(max),@successor)
            THROW 50071,'Native record guard successor differs',1;
        SET @actual=NULL;
        FETCH NEXT FROM guards INTO @name,@table,@definition,@expected;
    END;
    CLOSE guards;
    DEALLOCATE guards;
    COMMIT TRANSACTION;
    IF (@original_options & 16384)=0 SET XACT_ABORT OFF;
    IF (@original_options & 512)=0 SET NOCOUNT OFF;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    IF (@original_options & 16384)=0 SET XACT_ABORT OFF;
    IF (@original_options & 512)=0 SET NOCOUNT OFF;
    THROW;
END CATCH
