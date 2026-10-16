CREATE TABLE structured_content_objects (
    object_id TEXT COLLATE "C" PRIMARY KEY CHECK (object_id ~ '^[0-9a-f]{64}$'),
    size_bytes BIGINT NOT NULL CHECK (size_bytes>0),
    payload_text TEXT NOT NULL CHECK (
        json_typeof(payload_text::json)='object' AND octet_length(payload_text)=size_bytes
    )
);

CREATE TABLE structured_content_references (
    brane_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    object_id TEXT COLLATE "C" NOT NULL REFERENCES structured_content_objects(object_id),
    schema_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(schema_id))>0 AND schema_id=btrim(schema_id)),
    PRIMARY KEY (brane_id,object_id)
);

CREATE INDEX structured_content_reference_object ON structured_content_references(object_id);

CREATE FUNCTION structured_content_no_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Structured content and its references are immutable';
END;
$$;

CREATE TRIGGER structured_content_object_no_update BEFORE UPDATE ON structured_content_objects
    FOR EACH ROW EXECUTE FUNCTION structured_content_no_update();
CREATE TRIGGER structured_content_reference_no_update BEFORE UPDATE ON structured_content_references
    FOR EACH ROW EXECUTE FUNCTION structured_content_no_update();

CREATE FUNCTION structured_content_prune() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM structured_content_objects WHERE object_id=OLD.object_id
        AND NOT EXISTS (SELECT 1 FROM structured_content_references WHERE object_id=OLD.object_id);
    RETURN OLD;
END;
$$;
CREATE TRIGGER structured_content_reference_prune AFTER DELETE ON structured_content_references
    FOR EACH ROW EXECUTE FUNCTION structured_content_prune();

-- The fresh schema installs this reference after both parent tables exist.
ALTER TABLE scheduled_task_definitions ADD CONSTRAINT scheduled_definition_content_fk
    FOREIGN KEY(schedule_id, content_object_id)
    REFERENCES structured_content_references(brane_id, object_id);
