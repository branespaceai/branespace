-- Preserve exact text and multimodal vector-space identities in selected storage.
-- Existing text rows retain their original semantics and digests.
-- Settle the exact invalidated triggers in this DDL step, including the payload guard.
BEGIN
    EXECUTE IMMEDIATE q'~ALTER TABLE relevance_vector_spaces ADD (
    space_schema_id VARCHAR2(64 CHAR) DEFAULT 'model.embed.vector_space.v1' NOT NULL,
    raster_query_preprocessing_id VARCHAR2(255 CHAR),
    raster_document_preprocessing_id VARCHAR2(255 CHAR),
    pairing_text_text NUMBER(1) DEFAULT 0 NOT NULL CHECK (pairing_text_text IN (0,1)),
    pairing_text_raster NUMBER(1) DEFAULT 0 NOT NULL CHECK (pairing_text_raster IN (0,1)),
    pairing_raster_text NUMBER(1) DEFAULT 0 NOT NULL CHECK (pairing_raster_text IN (0,1)),
    pairing_raster_raster NUMBER(1) DEFAULT 0 NOT NULL CHECK (pairing_raster_raster IN (0,1)),
    CONSTRAINT relevance_space_profile CHECK (
        (space_schema_id='model.embed.vector_space.v1'
         AND raster_query_preprocessing_id IS NULL
         AND raster_document_preprocessing_id IS NULL
         AND pairing_text_text=0 AND pairing_text_raster=0
         AND pairing_raster_text=0 AND pairing_raster_raster=0)
        OR
        (space_schema_id='model.embed.multimodal.vector_space.v1'
         AND raster_query_preprocessing_id IS NOT NULL
         AND raster_document_preprocessing_id IS NOT NULL
         AND LENGTH(raster_query_preprocessing_id)>0
         AND LENGTH(raster_document_preprocessing_id)>0
         AND (pairing_text_raster=1 OR pairing_raster_text=1))
    )
)~';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_vector_immutable_0 COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_A6AA50C86BE2 COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_payload_dimensions COMPILE';
END;
/
