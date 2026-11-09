-- Preserve exact text and multimodal vector-space identities in selected storage.
-- Existing text rows retain their original semantics and digests.
ALTER TABLE relevance_vector_spaces ADD COLUMN space_schema_id TEXT DEFAULT 'model.embed.vector_space.v1' NOT NULL;

ALTER TABLE relevance_vector_spaces ADD COLUMN raster_query_preprocessing_id TEXT;

ALTER TABLE relevance_vector_spaces ADD COLUMN raster_document_preprocessing_id TEXT;

ALTER TABLE relevance_vector_spaces ADD COLUMN pairing_text_text INTEGER DEFAULT 0 NOT NULL CHECK (pairing_text_text IN (0,1));

ALTER TABLE relevance_vector_spaces ADD COLUMN pairing_text_raster INTEGER DEFAULT 0 NOT NULL CHECK (pairing_text_raster IN (0,1));

ALTER TABLE relevance_vector_spaces ADD COLUMN pairing_raster_text INTEGER DEFAULT 0 NOT NULL CHECK (pairing_raster_text IN (0,1));

ALTER TABLE relevance_vector_spaces ADD COLUMN pairing_raster_raster INTEGER DEFAULT 0 NOT NULL CHECK (pairing_raster_raster IN (0,1))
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
    );
