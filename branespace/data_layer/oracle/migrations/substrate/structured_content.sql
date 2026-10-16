CREATE TABLE structured_content_objects (
    object_id VARCHAR2(64 CHAR) PRIMARY KEY CHECK (REGEXP_LIKE(object_id,'^[0-9a-f]{64}$','c')),
    size_bytes NUMBER(19) NOT NULL CHECK (size_bytes>0),
    payload_text CLOB NOT NULL CHECK (payload_text IS JSON STRICT)
)
/
CREATE TABLE structured_content_references (
    brane_id VARCHAR2(512 CHAR) NOT NULL REFERENCES branes(id),
    object_id VARCHAR2(64 CHAR) NOT NULL REFERENCES structured_content_objects(object_id),
    schema_id VARCHAR2(512 CHAR) NOT NULL CHECK (schema_id=TRIM(schema_id)),
    PRIMARY KEY (brane_id,object_id)
)
/
CREATE INDEX structured_content_ref_object ON structured_content_references(object_id)
/
CREATE TRIGGER structured_content_no_update BEFORE UPDATE ON structured_content_objects
BEGIN
    RAISE_APPLICATION_ERROR(-20024,'Structured content is immutable');
END;
/
CREATE TRIGGER structured_content_ref_no_upd BEFORE UPDATE ON structured_content_references
BEGIN
    RAISE_APPLICATION_ERROR(-20024,'Structured content reference is immutable');
END;
/
CREATE TRIGGER structured_content_prune FOR DELETE ON structured_content_references
COMPOUND TRIGGER
    TYPE ObjectIds IS TABLE OF VARCHAR2(64 CHAR);
    removed ObjectIds := ObjectIds();
    AFTER EACH ROW IS
    BEGIN
        removed.EXTEND;
        removed(removed.LAST) := :OLD.object_id;
    END AFTER EACH ROW;
    AFTER STATEMENT IS
    BEGIN
        FORALL i IN 1..removed.COUNT
            DELETE FROM structured_content_objects WHERE object_id=removed(i)
                AND NOT EXISTS (
                    SELECT 1 FROM structured_content_references WHERE object_id=removed(i)
                );
    END AFTER STATEMENT;
END;
/

-- Installed after the fresh schema has created both parent tables.
ALTER TABLE scheduled_task_definitions ADD CONSTRAINT scheduled_definition_content_fk
    FOREIGN KEY(schedule_id, content_object_id)
    REFERENCES structured_content_references(brane_id, object_id)
/
