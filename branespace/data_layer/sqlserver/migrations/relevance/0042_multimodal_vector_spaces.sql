-- Preserve exact text and multimodal vector-space identities in selected storage.
-- Existing text rows retain their original semantics and digests.
ALTER TABLE relevance_vector_spaces ADD
    space_schema_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT 'model.embed.vector_space.v1' WITH VALUES,
    raster_query_preprocessing_id NVARCHAR(510) COLLATE Latin1_General_100_BIN2_UTF8,
    raster_document_preprocessing_id NVARCHAR(510) COLLATE Latin1_General_100_BIN2_UTF8,
    pairing_text_text INTEGER NOT NULL DEFAULT 0 WITH VALUES CHECK (pairing_text_text IN (0,1)),
    pairing_text_raster INTEGER NOT NULL DEFAULT 0 WITH VALUES CHECK (pairing_text_raster IN (0,1)),
    pairing_raster_text INTEGER NOT NULL DEFAULT 0 WITH VALUES CHECK (pairing_raster_text IN (0,1)),
    pairing_raster_raster INTEGER NOT NULL DEFAULT 0 WITH VALUES CHECK (pairing_raster_raster IN (0,1)),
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
         AND DATALENGTH(raster_query_preprocessing_id)>0
         AND DATALENGTH(raster_document_preprocessing_id)>0
         AND (pairing_text_raster=1 OR pairing_raster_text=1))
    )
/
