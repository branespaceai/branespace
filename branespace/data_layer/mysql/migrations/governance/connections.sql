-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE connections (
    connection_id VARCHAR(37) PRIMARY KEY,
    display_name LONGTEXT NOT NULL,
    connection_type_id LONGTEXT NOT NULL,
    declaring_plugin_id LONGTEXT NOT NULL,
    connection_type_digest VARCHAR(71) NOT NULL,
    settings_json LONGTEXT NOT NULL CHECK (JSON_VALID(settings_json)=1),
    secret_refs_json LONGTEXT NOT NULL CHECK (JSON_VALID(secret_refs_json)=1),
    status VARCHAR(8) NOT NULL CHECK (status IN ('active', 'disabled', 'deleted')),
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    updated_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    disabled_at VARCHAR(24),
    deleted_at VARCHAR(24),
    CHECK (
        (status='active' AND disabled_at IS NULL AND deleted_at IS NULL)
        OR (status='disabled' AND disabled_at IS NOT NULL AND deleted_at IS NULL)
        OR (status='deleted' AND deleted_at IS NOT NULL)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE connection_defaults (
    type_key BINARY(32) PRIMARY KEY,
    connection_type_id LONGTEXT NOT NULL,
    connection_id VARCHAR(37) NOT NULL,
    set_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    FOREIGN KEY (connection_id) REFERENCES connections(connection_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
