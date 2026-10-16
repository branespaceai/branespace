CREATE TABLE structured_content_objects (
    object_id VARCHAR(64) PRIMARY KEY CHECK (REGEXP_LIKE(object_id,'^[0-9a-f]{64}$','c')),
    size_bytes BIGINT NOT NULL CHECK (size_bytes>0),
    payload_text LONGTEXT NOT NULL,
    CHECK (
        JSON_VALID(payload_text) AND JSON_TYPE(CAST(payload_text AS JSON))='OBJECT'
        AND OCTET_LENGTH(payload_text)=size_bytes
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE structured_content_references (
    brane_id VARCHAR(512) NOT NULL,
    object_id VARCHAR(64) NOT NULL,
    schema_id VARCHAR(512) NOT NULL CHECK (CHAR_LENGTH(TRIM(schema_id))>0 AND schema_id=TRIM(schema_id)),
    PRIMARY KEY (brane_id,object_id),
    FOREIGN KEY (brane_id) REFERENCES branes(id),
    FOREIGN KEY (object_id) REFERENCES structured_content_objects(object_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX structured_content_ref_object ON structured_content_references(object_id)
/
CREATE TRIGGER structured_content_no_update BEFORE UPDATE ON structured_content_objects FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Structured content is immutable';
END
/
CREATE TRIGGER structured_content_ref_no_upd BEFORE UPDATE ON structured_content_references FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Structured content reference is immutable';
END
/
CREATE TRIGGER structured_content_prune AFTER DELETE ON structured_content_references FOR EACH ROW
BEGIN
    DELETE FROM structured_content_objects WHERE object_id=OLD.object_id
        AND NOT EXISTS (SELECT 1 FROM structured_content_references WHERE object_id=OLD.object_id);
END
/

-- Installed after the fresh schema has created both parent tables.
ALTER TABLE scheduled_task_definitions ADD CONSTRAINT scheduled_definition_content_fk
    FOREIGN KEY(schedule_id, content_object_id)
    REFERENCES structured_content_references(brane_id, object_id)
/
