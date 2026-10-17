-- Operator-owned preparation journals; events retain canonical facts.
CREATE TABLE plugin_record_field_layouts (
    layout_digest VARCHAR(71) PRIMARY KEY,
    type_key BINARY(32) NOT NULL UNIQUE,
    declaring_plugin_id LONGTEXT NOT NULL,
    record_type_id LONGTEXT NOT NULL,
    declaration_digest VARCHAR(71) NOT NULL,
    compiler_id VARCHAR(128) NOT NULL,
    root_table VARCHAR(64) NOT NULL UNIQUE,
    runtime_account VARCHAR(288) NOT NULL,
    layout_brane_id VARCHAR(512) NOT NULL UNIQUE,
    intent_event_id VARCHAR(512) NOT NULL UNIQUE,
    completion_event_id VARCHAR(512) UNIQUE,
    FOREIGN KEY(layout_brane_id) REFERENCES branes(id),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(completion_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE plugin_record_field_objects (
    layout_digest VARCHAR(71) NOT NULL,
    ordinal BIGINT NOT NULL CHECK(ordinal>=0),
    object_name VARCHAR(64) NOT NULL UNIQUE,
    object_kind VARCHAR(7) NOT NULL CHECK(object_kind IN ('table','trigger')),
    definition_digest VARCHAR(71) NOT NULL,
    PRIMARY KEY(layout_digest,ordinal),
    FOREIGN KEY(layout_digest) REFERENCES plugin_record_field_layouts(layout_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE plugin_record_field_steps (
    layout_digest VARCHAR(71) NOT NULL,
    ordinal BIGINT NOT NULL,
    step VARCHAR(6) NOT NULL CHECK(step IN ('object','grant')),
    intent_event_id VARCHAR(512) NOT NULL UNIQUE,
    completion_event_id VARCHAR(512) UNIQUE,
    PRIMARY KEY(layout_digest,ordinal,step),
    FOREIGN KEY(layout_digest,ordinal) REFERENCES plugin_record_field_objects(layout_digest,ordinal),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(completion_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE plugin_record_schema_preparations (
    request_digest VARCHAR(71) PRIMARY KEY,
    declaring_plugin_id LONGTEXT NOT NULL,
    plugin_version LONGTEXT NOT NULL,
    manifest_digest VARCHAR(71) NOT NULL,
    runtime_artifact_revision VARCHAR(71),
    runtime_account VARCHAR(288) NOT NULL,
    preparation_brane_id VARCHAR(512) NOT NULL UNIQUE,
    intent_event_id VARCHAR(512) NOT NULL UNIQUE,
    completion_event_id VARCHAR(512) UNIQUE,
    FOREIGN KEY(preparation_brane_id) REFERENCES branes(id),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(completion_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE plugin_record_preparation_layouts (
    request_digest VARCHAR(71) NOT NULL,
    layout_digest VARCHAR(71) NOT NULL,
    ordinal BIGINT NOT NULL CHECK(ordinal>=0),
    PRIMARY KEY(request_digest,layout_digest),
    UNIQUE(request_digest,ordinal),
    FOREIGN KEY(request_digest) REFERENCES plugin_record_schema_preparations(request_digest),
    FOREIGN KEY(layout_digest) REFERENCES plugin_record_field_layouts(layout_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
