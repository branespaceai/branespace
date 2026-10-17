-- Native field preparation is operator-owned; facts remain canonical events.
CREATE TABLE plugin_record_field_layouts (
    layout_digest VARCHAR2(71 BYTE) PRIMARY KEY,
    type_key RAW(32) NOT NULL UNIQUE,
    declaring_plugin_id CLOB NOT NULL,
    record_type_id CLOB NOT NULL,
    declaration_digest VARCHAR2(71 BYTE) NOT NULL,
    compiler_id VARCHAR2(128 BYTE) NOT NULL,
    root_table VARCHAR2(128 BYTE) NOT NULL UNIQUE,
    runtime_user VARCHAR2(128 BYTE) NOT NULL,
    layout_brane_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    intent_event_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id VARCHAR2(512 CHAR) UNIQUE REFERENCES events(id)
)
/
CREATE TABLE plugin_record_field_objects (
    layout_digest VARCHAR2(71 BYTE) NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal NUMBER(5) NOT NULL CHECK (ordinal>=0),
    object_name VARCHAR2(128 BYTE) NOT NULL UNIQUE,
    object_kind VARCHAR2(7 BYTE) NOT NULL CHECK (object_kind IN ('table','trigger')),
    definition_digest VARCHAR2(71 BYTE) NOT NULL,
    PRIMARY KEY (layout_digest,ordinal)
)
/
CREATE TABLE plugin_record_field_steps (
    layout_digest VARCHAR2(71 BYTE) NOT NULL,
    ordinal NUMBER(5) NOT NULL,
    step VARCHAR2(6 BYTE) NOT NULL CHECK (step IN ('object','grant')),
    intent_event_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id VARCHAR2(512 CHAR) UNIQUE REFERENCES events(id),
    PRIMARY KEY (layout_digest,ordinal,step),
    FOREIGN KEY (layout_digest,ordinal) REFERENCES plugin_record_field_objects(layout_digest,ordinal)
)
/
CREATE TABLE plugin_record_schema_preparations (
    request_digest VARCHAR2(71 BYTE) PRIMARY KEY,
    declaring_plugin_id CLOB NOT NULL,
    plugin_version CLOB NOT NULL,
    manifest_digest VARCHAR2(71 BYTE) NOT NULL,
    runtime_artifact_revision VARCHAR2(71 BYTE),
    runtime_user VARCHAR2(128 BYTE) NOT NULL,
    preparation_brane_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    intent_event_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id VARCHAR2(512 CHAR) UNIQUE REFERENCES events(id)
)
/
CREATE TABLE plugin_record_preparation_layouts (
    request_digest VARCHAR2(71 BYTE) NOT NULL REFERENCES plugin_record_schema_preparations(request_digest),
    layout_digest VARCHAR2(71 BYTE) NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal NUMBER(5) NOT NULL CHECK (ordinal>=0),
    PRIMARY KEY (request_digest,layout_digest),
    UNIQUE (request_digest,ordinal)
)
/
-- Only recorded triggers can be inspected; no dictionary-wide privilege.
CREATE VIEW plugin_record_object_metadata BEQUEATH DEFINER AS
SELECT object_name,DBMS_METADATA.GET_XML('TRIGGER',object_name) AS definition
FROM plugin_record_field_objects WHERE object_kind='trigger'
WITH READ ONLY
/
