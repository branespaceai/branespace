-- Exact structured bodies remain database data; physical artifacts stay files.
CREATE TABLE structured_content_objects (
    object_id TEXT PRIMARY KEY NOT NULL CHECK (
        length(object_id)=64 AND object_id NOT GLOB '*[^0-9a-f]*'
    ),
    size_bytes INTEGER NOT NULL CHECK (size_bytes>0),
    payload_text TEXT NOT NULL CHECK (
        typeof(payload_text)='text' AND json_valid(payload_text)
        AND json_type(payload_text)='object'
        AND length(CAST(payload_text AS BLOB))=size_bytes
    )
);

CREATE TABLE structured_content_references (
    brane_id TEXT NOT NULL REFERENCES branes(id),
    object_id TEXT NOT NULL REFERENCES structured_content_objects(object_id),
    schema_id TEXT NOT NULL CHECK (length(trim(schema_id))>0 AND schema_id=trim(schema_id)),
    PRIMARY KEY (brane_id,object_id)
);

CREATE INDEX structured_content_reference_object ON structured_content_references(object_id);

CREATE TRIGGER structured_content_object_no_update BEFORE UPDATE ON structured_content_objects
BEGIN
    SELECT RAISE(ABORT, 'Structured content is immutable');
END;

CREATE TRIGGER structured_content_reference_no_update BEFORE UPDATE ON structured_content_references
BEGIN
    SELECT RAISE(ABORT, 'Structured content reference is immutable');
END;

-- Removing the last brane reference removes its body in the same DB transaction.
CREATE TRIGGER structured_content_reference_prune AFTER DELETE ON structured_content_references
BEGIN
    DELETE FROM structured_content_objects WHERE object_id=OLD.object_id
        AND NOT EXISTS (
            SELECT 1 FROM structured_content_references WHERE object_id=OLD.object_id
        );
END;
