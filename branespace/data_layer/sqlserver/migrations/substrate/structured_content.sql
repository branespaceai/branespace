CREATE TABLE structured_content_objects (
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY CHECK (
        DATALENGTH(object_id)=128 AND object_id NOT LIKE N'%[^0-9a-f]%'
    ),
    size_bytes BIGINT NOT NULL CHECK (size_bytes>0),
    payload_text NVARCHAR(MAX) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK (
        ISJSON(payload_text,OBJECT)=1
        AND DATALENGTH(CONVERT(VARCHAR(MAX),payload_text COLLATE Latin1_General_100_BIN2_UTF8))=size_bytes
    )
)
/
CREATE TABLE structured_content_references (
    brane_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES branes(id),
    object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES structured_content_objects(object_id),
    schema_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        LEN(TRIM(schema_id))>0 AND DATALENGTH(schema_id)=DATALENGTH(TRIM(schema_id))
    ),
    PRIMARY KEY NONCLUSTERED (brane_id,object_id)
)
/
CREATE INDEX structured_content_ref_object ON structured_content_references(object_id)
/
CREATE TRIGGER structured_content_no_update ON structured_content_objects INSTEAD OF UPDATE
AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Structured content is immutable',1; END
/
CREATE TRIGGER structured_content_ref_no_upd ON structured_content_references INSTEAD OF UPDATE
AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Structured content reference is immutable',1; END
/
CREATE TRIGGER structured_content_prune ON structured_content_references AFTER DELETE
AS BEGIN
    SET XACT_ABORT OFF; SET NOCOUNT ON;
    DELETE o FROM structured_content_objects o JOIN deleted d ON d.object_id=o.object_id
        WHERE NOT EXISTS (SELECT 1 FROM structured_content_references r WHERE r.object_id=o.object_id);
END
/

-- Installed after the fresh schema has created both parent tables.
ALTER TABLE scheduled_task_definitions ADD CONSTRAINT scheduled_definition_content_fk
    FOREIGN KEY(schedule_id, content_object_id)
    REFERENCES structured_content_references(brane_id, object_id)
/
