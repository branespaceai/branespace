CREATE TABLE plugin_lifecycle (
    plugin_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    version nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_root nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    manifest_path nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('installed','enabled','disabled')),
    installed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL
)
/
CREATE TABLE settings (
    coordinate_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    scope_key BINARY(32) NOT NULL,
    document_key BINARY(32) NOT NULL,
    scope_type nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    scope_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    setting_key nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    value_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(value_json,VALUE)=1),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL
)
/
CREATE INDEX settings_scope_idx ON settings (scope_key)
/
CREATE INDEX settings_document_idx ON settings (document_key)
/
