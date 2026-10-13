-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE plugin_lifecycle (
    plugin_key BINARY(32) PRIMARY KEY,
    plugin_id LONGTEXT NOT NULL,
    name LONGTEXT NOT NULL,
    version LONGTEXT NOT NULL,
    source_root LONGTEXT NOT NULL,
    manifest_path LONGTEXT NOT NULL,
    state VARCHAR(9) NOT NULL CHECK (state IN ('installed','enabled','disabled')),
    installed_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    updated_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE settings (
    coordinate_key BINARY(32) PRIMARY KEY,
    scope_key BINARY(32) NOT NULL,
    document_key BINARY(32) NOT NULL,
    scope_type LONGTEXT NOT NULL,
    scope_id LONGTEXT NOT NULL,
    setting_key LONGTEXT NOT NULL,
    value_json LONGTEXT NOT NULL CHECK (JSON_VALID(value_json)=1),
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    updated_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX settings_scope_idx ON settings (scope_key)
/
CREATE INDEX settings_document_idx ON settings (document_key)
/
