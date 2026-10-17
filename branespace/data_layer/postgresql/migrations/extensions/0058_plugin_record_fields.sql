-- Normalized preparation projections. Canonical facts are branes/events; no
-- plugin document, caller SQL or credential is retained in the schema journal.
CREATE TABLE plugin_record_field_layouts (
    layout_digest TEXT PRIMARY KEY NOT NULL,
    declaring_plugin_id TEXT NOT NULL,
    record_type_id TEXT NOT NULL,
    declaration_digest TEXT NOT NULL,
    compiler_id TEXT NOT NULL,
    root_table TEXT NOT NULL UNIQUE,
    runtime_user TEXT NOT NULL,
    catalog_digest TEXT,
    layout_brane_id TEXT NOT NULL UNIQUE REFERENCES branes(id),
    intent_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id TEXT UNIQUE REFERENCES events(id),
    CHECK ((catalog_digest IS NULL) = (completion_event_id IS NULL)),
    UNIQUE (declaring_plugin_id, record_type_id, compiler_id)
);
CREATE TABLE plugin_record_field_objects (
    layout_digest TEXT NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    object_name TEXT NOT NULL UNIQUE,
    object_kind TEXT NOT NULL CHECK (object_kind IN ('table','trigger','function')),
    definition_digest TEXT NOT NULL,
    PRIMARY KEY (layout_digest, ordinal)
);
CREATE TABLE plugin_record_schema_preparations (
    request_digest TEXT PRIMARY KEY NOT NULL,
    declaring_plugin_id TEXT NOT NULL,
    plugin_version TEXT NOT NULL,
    manifest_digest TEXT NOT NULL,
    runtime_artifact_revision TEXT,
    runtime_user TEXT NOT NULL,
    preparation_brane_id TEXT NOT NULL UNIQUE REFERENCES branes(id),
    intent_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id TEXT UNIQUE REFERENCES events(id)
);
CREATE TABLE plugin_record_preparation_layouts (
    request_digest TEXT NOT NULL REFERENCES plugin_record_schema_preparations(request_digest),
    layout_digest TEXT NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    PRIMARY KEY (request_digest, layout_digest),
    UNIQUE (request_digest, ordinal)
);
