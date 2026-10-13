CREATE TABLE plugin_lifecycle (
    plugin_key RAW(32) PRIMARY KEY,
    plugin_id CLOB NOT NULL,
    name CLOB NOT NULL,
    version CLOB NOT NULL,
    source_root CLOB NOT NULL,
    manifest_path CLOB NOT NULL,
    state VARCHAR2(9 BYTE) NOT NULL CHECK (state IN ('installed','enabled','disabled')),
    installed_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    updated_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
CREATE TABLE settings (
    coordinate_key RAW(32) PRIMARY KEY,
    scope_key RAW(32) NOT NULL,
    document_key RAW(32) NOT NULL,
    scope_type CLOB NOT NULL,
    scope_id CLOB NOT NULL,
    setting_key CLOB NOT NULL,
    value_json CLOB NOT NULL CHECK (value_json IS JSON STRICT),
    created_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    updated_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
CREATE INDEX settings_scope_idx ON settings(scope_key)
/
CREATE INDEX settings_document_idx ON settings(document_key)
/
