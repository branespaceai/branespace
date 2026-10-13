CREATE TABLE connections (
    connection_id nvarchar(37) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    display_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    connection_type_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    declaring_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    connection_type_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    settings_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(settings_json,VALUE)=1),
    secret_refs_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(secret_refs_json,VALUE)=1),
    status nvarchar(8) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active', 'disabled', 'deleted')),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    disabled_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    deleted_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    CHECK (
        (status='active' AND disabled_at IS NULL AND deleted_at IS NULL)
        OR (status='disabled' AND disabled_at IS NOT NULL AND deleted_at IS NULL)
        OR (status='deleted' AND deleted_at IS NOT NULL)
    )
)
/
CREATE TABLE connection_defaults (
    type_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    connection_type_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    connection_id nvarchar(37) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    set_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    FOREIGN KEY (connection_id) REFERENCES connections(connection_id)
)
/
