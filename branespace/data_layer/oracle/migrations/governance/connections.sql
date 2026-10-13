-- Settings and credential references only; no credential values.
CREATE TABLE connections (
    connection_id VARCHAR2(37 BYTE) PRIMARY KEY,
    display_name CLOB NOT NULL,
    connection_type_id CLOB NOT NULL,
    declaring_plugin_id CLOB NOT NULL,
    connection_type_digest VARCHAR2(71 BYTE) NOT NULL,
    settings_json CLOB NOT NULL CHECK (settings_json IS JSON STRICT),
    secret_refs_json CLOB NOT NULL CHECK (secret_refs_json IS JSON STRICT),
    status VARCHAR2(8 BYTE) NOT NULL CHECK (status IN ('active', 'disabled', 'deleted')),
    created_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    updated_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL,
    disabled_at VARCHAR2(24 BYTE),
    deleted_at VARCHAR2(24 BYTE),
    CHECK (
        (status='active' AND disabled_at IS NULL AND deleted_at IS NULL)
        OR (status='disabled' AND disabled_at IS NOT NULL AND deleted_at IS NULL)
        OR (status='deleted' AND deleted_at IS NOT NULL)
    )
)
/
CREATE TABLE connection_defaults (
    type_key RAW(32) PRIMARY KEY,
    connection_type_id CLOB NOT NULL,
    connection_id VARCHAR2(37 BYTE) NOT NULL REFERENCES connections(connection_id),
    set_at VARCHAR2(24 BYTE) DEFAULT
        TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"') NOT NULL
)
/
