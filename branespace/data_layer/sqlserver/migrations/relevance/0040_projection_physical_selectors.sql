-- Replace the two non-seekable computed selectors with trigger-derived values.
-- Exact source identities and all residual comparisons remain unchanged.
DROP INDEX relevance_projection_source_idx ON relevance_host_projection_coordination
/
DROP INDEX relevance_projection_plugin_latest_idx ON relevance_host_projection_coordination
/
ALTER TABLE relevance_host_projection_coordination DROP COLUMN source_coordinate_key,source_plugin_key
/
ALTER TABLE relevance_host_projection_coordination ADD source_coordinate_key binary(32) NULL,source_plugin_key binary(32) NULL
/
CREATE INDEX relevance_projection_source_idx ON relevance_host_projection_coordination
    (source_coordinate_key,lifecycle_state,job_id)
/
CREATE INDEX relevance_projection_plugin_latest_idx ON relevance_host_projection_coordination
    (source_plugin_key,coordination_sequence DESC)
/
-- Column DDL is a preceding receipt, so this batch compiles against ordinary keys.
-- Only the old INSTEAD OF UPDATE must be bypassed: its fixed assignments omit them.
-- Keep the existing indexed AFTER guards and clocks active throughout backfill.
DECLARE @original_options int=@@OPTIONS;
SET NOCOUNT ON;
SET XACT_ABORT ON;
BEGIN TRY
    BEGIN TRANSACTION;
    DISABLE TRIGGER relevance_host_projection_coordination_before_update ON relevance_host_projection_coordination;
    UPDATE relevance_host_projection_coordination SET
        source_coordinate_key=[__core__].core_scoped_grant_coordinate(source_authority_id,source_corpus_id,
            [__core__].core_json_scalar(authorization_json,N'$',N'source_plugin_id',N'1'),
            N'relevance.projection.source',N'v1'),
        source_plugin_key=[__core__].core_scoped_grant_coordinate(N'all',N'all',
            [__core__].core_json_scalar(authorization_json,N'$',N'source_plugin_id',N'1'),
            N'relevance.projection.plugin',N'v1');
    ENABLE TRIGGER relevance_host_projection_coordination_before_update ON relevance_host_projection_coordination;
    COMMIT TRANSACTION;
    IF (@original_options & 16384)=0 SET XACT_ABORT OFF;
    IF (@original_options & 512)=0 SET NOCOUNT OFF;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    IF (@original_options & 16384)=0 SET XACT_ABORT OFF;
    IF (@original_options & 512)=0 SET NOCOUNT OFF;
    THROW;
END CATCH
/
