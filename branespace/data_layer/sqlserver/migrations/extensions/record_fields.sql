-- Operator-owned preparation projections; canonical facts remain branes/events.
CREATE TABLE plugin_record_field_layouts (
    layout_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    type_key BINARY(32) NOT NULL UNIQUE NONCLUSTERED,
    declaring_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    record_type_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    declaration_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    compiler_id nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    root_table nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL UNIQUE NONCLUSTERED,
    runtime_user nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    catalog_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    layout_brane_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL UNIQUE NONCLUSTERED REFERENCES branes(id),
    intent_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL UNIQUE NONCLUSTERED REFERENCES events(id),
    completion_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 REFERENCES events(id),
    CHECK ((catalog_digest IS NULL AND completion_event_id IS NULL) OR
           (catalog_digest IS NOT NULL AND completion_event_id IS NOT NULL))
)
/
CREATE UNIQUE INDEX plugin_record_field_layouts_settled ON plugin_record_field_layouts(completion_event_id) WHERE completion_event_id IS NOT NULL
/
CREATE TABLE plugin_record_field_objects (
    layout_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal BIGINT NOT NULL CHECK(ordinal>=0),
    object_name nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL UNIQUE NONCLUSTERED,
    object_kind nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(object_kind IN ('table','trigger')),
    definition_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED(layout_digest,ordinal)
)
/
CREATE TABLE plugin_record_schema_preparations (
    request_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    declaring_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    plugin_version nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    manifest_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    runtime_artifact_revision nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    runtime_user nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    preparation_brane_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL UNIQUE NONCLUSTERED REFERENCES branes(id),
    intent_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL UNIQUE NONCLUSTERED REFERENCES events(id),
    completion_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 REFERENCES events(id)
)
/
CREATE UNIQUE INDEX plugin_record_schema_preparations_settled ON plugin_record_schema_preparations(completion_event_id) WHERE completion_event_id IS NOT NULL
/
CREATE TABLE plugin_record_preparation_layouts (
    request_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES plugin_record_schema_preparations(request_digest),
    layout_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal BIGINT NOT NULL CHECK(ordinal>=0),
    PRIMARY KEY NONCLUSTERED(request_digest,layout_digest),
    UNIQUE NONCLUSTERED(request_digest,ordinal)
)
/
