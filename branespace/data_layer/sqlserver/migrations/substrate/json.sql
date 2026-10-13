CREATE FUNCTION [__core__].core_json_number(@value nvarchar(max))
RETURNS nvarchar(max)
AS
BEGIN
    DECLARE @sign nvarchar(1)=N'',@exponent bigint=0,@position int,@scale bigint=0,@zeros bigint;
    IF LEFT(@value,1)=N'-' BEGIN SET @sign=N'-'; SET @value=SUBSTRING(@value,2,LEN(@value)); END;
    SET @position=CHARINDEX(N'e',LOWER(@value));
    IF @position>0 BEGIN
        SET @exponent=TRY_CONVERT(bigint,SUBSTRING(@value,@position+1,LEN(@value)));
        IF @exponent IS NULL OR @exponent NOT BETWEEN -1000000000 AND 1000000000 RETURN NULL;
        SET @value=LEFT(@value,@position-1);
    END;
    SET @position=CHARINDEX(N'.',@value);
    IF @position>0 BEGIN SET @scale=LEN(@value)-@position; SET @value=REPLACE(@value,N'.',N''); END;
    SET @position=PATINDEX(N'%[^0]%',@value COLLATE Latin1_General_100_BIN2_UTF8);
    IF @position=0 RETURN N'0';
    SET @value=SUBSTRING(@value,@position,LEN(@value));
    SET @zeros=PATINDEX(N'%[^0]%',REVERSE(@value) COLLATE Latin1_General_100_BIN2_UTF8)-1;
    SET @value=LEFT(@value,LEN(@value)-@zeros);
    RETURN @sign+@value+N'e'+CONVERT(nvarchar(32),@exponent+@zeros-@scale);
END
/
CREATE FUNCTION [__core__].core_json_equal(@left nvarchar(max),@right nvarchar(max))
RETURNS bit
AS
BEGIN
    IF @left IS NULL OR @right IS NULL RETURN NULL;
    IF ISJSON(@left,VALUE)<>1 OR ISJSON(@right,VALUE)<>1 RETURN 0;
    DECLARE @pending TABLE (id bigint IDENTITY(1,1),l nvarchar(max),r nvarchar(max),lt int,rt int);
    DECLARE @lentries TABLE ([key] nvarchar(4000),[value] nvarchar(max),[type] int);
    DECLARE @rentries TABLE ([key] nvarchar(4000),[value] nvarchar(max),[type] int);
    INSERT INTO @pending(l,r,lt,rt)
        SELECT l.value,r.value,l.type,r.type FROM OPENJSON(N'['+@left+N']') l CROSS JOIN OPENJSON(N'['+@right+N']') r;
    DECLARE @id bigint,@l nvarchar(max),@r nvarchar(max),@lt int,@rt int;
    WHILE EXISTS (SELECT 1 FROM @pending) BEGIN
        SELECT TOP (1) @id=id,@l=l,@r=r,@lt=lt,@rt=rt FROM @pending ORDER BY id DESC;
        DELETE FROM @pending WHERE id=@id;
        IF @lt<>@rt RETURN 0;
        IF @lt IN (1,3) AND CONVERT(varbinary(max),@l)<>CONVERT(varbinary(max),@r) RETURN 0;
        IF @lt=2 BEGIN
            SET @l=[__core__].core_json_number(@l); SET @r=[__core__].core_json_number(@r);
            IF @l IS NULL OR @r IS NULL OR CONVERT(varbinary(max),@l)<>CONVERT(varbinary(max),@r) RETURN 0;
        END;
        IF @lt IN (4,5) BEGIN
            DELETE FROM @lentries; DELETE FROM @rentries;
            INSERT INTO @lentries SELECT [key],[value],[type] FROM OPENJSON(@l);
            INSERT INTO @rentries SELECT [key],[value],[type] FROM OPENJSON(@r);
            IF EXISTS (SELECT CONVERT(varbinary(8000),[key]) FROM @lentries GROUP BY CONVERT(varbinary(8000),[key]) HAVING COUNT(*)>1)
               OR EXISTS (SELECT CONVERT(varbinary(8000),[key]) FROM @rentries GROUP BY CONVERT(varbinary(8000),[key]) HAVING COUNT(*)>1) RETURN 0;
            IF EXISTS (SELECT 1 FROM @lentries l FULL JOIN @rentries r
                ON CONVERT(varbinary(8000),l.[key])=CONVERT(varbinary(8000),r.[key])
                WHERE l.[key] IS NULL OR r.[key] IS NULL) RETURN 0;
            INSERT INTO @pending(l,r,lt,rt)
                SELECT l.value,r.value,l.type,r.type FROM @lentries l JOIN @rentries r
                ON CONVERT(varbinary(8000),l.[key])=CONVERT(varbinary(8000),r.[key]);
        END;
    END;
    RETURN 1;
END
/
CREATE FUNCTION [__core__].core_json_type(
    @document nvarchar(max), @parent nvarchar(4000), @key nvarchar(4000)
) RETURNS tinyint AS
BEGIN
    IF ISJSON(@document,VALUE)<>1 RETURN NULL;
    IF @parent IS NULL
        RETURN (SELECT [type] FROM OPENJSON(CONCAT(N'[',@document,N']')));
    RETURN (SELECT [type] FROM OPENJSON(@document,@parent)
        WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),@key));
END
/
CREATE FUNCTION [__core__].core_json_scalar(
    @document nvarchar(max), @parent nvarchar(4000), @key nvarchar(4000),
    @types varchar(11)
) RETURNS nvarchar(max) AS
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
CREATE FUNCTION [__core__].core_json_fragment(
    @document nvarchar(max), @parent nvarchar(4000), @key nvarchar(4000)
) RETURNS nvarchar(max) AS
BEGIN
    DECLARE @type tinyint=[__core__].core_json_type(@document,@parent,@key);
    IF @type IS NULL RETURN NULL;
    IF @type=0 RETURN N'null';
    DECLARE @value nvarchar(max)=[__core__].core_json_scalar(@document,@parent,@key,'1,2,3,4,5');
    IF @type=1 RETURN N'"'+STRING_ESCAPE(@value,'json')+N'"';
    RETURN @value;
END
/
