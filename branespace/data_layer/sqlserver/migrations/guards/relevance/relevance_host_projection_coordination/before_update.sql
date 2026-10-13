CREATE TRIGGER relevance_host_projection_coordination_before_update ON relevance_host_projection_coordination INSTEAD OF UPDATE AS
BEGIN
 SET XACT_ABORT OFF;
 SET NOCOUNT ON;
-- relevance_projection_acquisition_guard
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g297bb1aa_new_acquisition_generation BIGINT;
 DECLARE @g297bb1aa_new_checkpoint_revision BIGINT;
 DECLARE @g297bb1aa_new_coverage_state nvarchar(32);
 DECLARE @g297bb1aa_new_indexed_through_revision BIGINT;
 DECLARE @g297bb1aa_new_inflight_operation_id nvarchar(max);
 DECLARE @g297bb1aa_new_invalidated_at nvarchar(max);
 DECLARE @g297bb1aa_new_last_acquired_at nvarchar(max);
 DECLARE @g297bb1aa_new_lifecycle_state nvarchar(32);
 DECLARE @g297bb1aa_new_promoted_at nvarchar(max);
 DECLARE @g297bb1aa_new_promotion_checkpoint_digest nvarchar(71);
 DECLARE @g297bb1aa_new_promotion_reserved_at nvarchar(max);
 DECLARE @g297bb1aa_new_settled_operation_id nvarchar(max);
 DECLARE @g297bb1aa_new_target_corpus_revision BIGINT;
 DECLARE @g297bb1aa_new_target_revision BIGINT;
 DECLARE @g297bb1aa_old_acquisition_generation BIGINT;
 DECLARE @g297bb1aa_old_checkpoint_revision BIGINT;
 DECLARE @g297bb1aa_old_coverage_state nvarchar(32);
 DECLARE @g297bb1aa_old_indexed_through_revision BIGINT;
 DECLARE @g297bb1aa_old_inflight_operation_id nvarchar(max);
 DECLARE @g297bb1aa_old_invalidated_at nvarchar(max);
 DECLARE @g297bb1aa_old_job_id nvarchar(36);
 DECLARE @g297bb1aa_old_last_acquired_at nvarchar(max);
 DECLARE @g297bb1aa_old_lifecycle_state nvarchar(32);
 DECLARE @g297bb1aa_old_promoted_at nvarchar(max);
 DECLARE @g297bb1aa_old_promotion_checkpoint_digest nvarchar(71);
 DECLARE @g297bb1aa_old_promotion_reserved_at nvarchar(max);
 DECLARE @g297bb1aa_old_settled_operation_id nvarchar(max);
 DECLARE @g297bb1aa_old_target_corpus_revision BIGINT;
 DECLARE @g297bb1aa_old_target_revision BIGINT;
 DECLARE @g297bb1aa_valid BIGINT;
 DECLARE g297bb1aa_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[acquisition_generation],i.[checkpoint_revision],i.[coverage_state],i.[indexed_through_revision],i.[inflight_operation_id],i.[invalidated_at],i.[last_acquired_at],i.[lifecycle_state],i.[promoted_at],i.[promotion_checkpoint_digest],i.[promotion_reserved_at],i.[settled_operation_id],i.[target_corpus_revision],i.[target_revision],d.[acquisition_generation],d.[checkpoint_revision],d.[coverage_state],d.[indexed_through_revision],d.[inflight_operation_id],d.[invalidated_at],d.[job_id],d.[last_acquired_at],d.[lifecycle_state],d.[promoted_at],d.[promotion_checkpoint_digest],d.[promotion_reserved_at],d.[settled_operation_id],d.[target_corpus_revision],d.[target_revision] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id]);
 OPEN g297bb1aa_rows;
 FETCH NEXT FROM g297bb1aa_rows INTO @g297bb1aa_new_acquisition_generation,@g297bb1aa_new_checkpoint_revision,@g297bb1aa_new_coverage_state,@g297bb1aa_new_indexed_through_revision,@g297bb1aa_new_inflight_operation_id,@g297bb1aa_new_invalidated_at,@g297bb1aa_new_last_acquired_at,@g297bb1aa_new_lifecycle_state,@g297bb1aa_new_promoted_at,@g297bb1aa_new_promotion_checkpoint_digest,@g297bb1aa_new_promotion_reserved_at,@g297bb1aa_new_settled_operation_id,@g297bb1aa_new_target_corpus_revision,@g297bb1aa_new_target_revision,@g297bb1aa_old_acquisition_generation,@g297bb1aa_old_checkpoint_revision,@g297bb1aa_old_coverage_state,@g297bb1aa_old_indexed_through_revision,@g297bb1aa_old_inflight_operation_id,@g297bb1aa_old_invalidated_at,@g297bb1aa_old_job_id,@g297bb1aa_old_last_acquired_at,@g297bb1aa_old_lifecycle_state,@g297bb1aa_old_promoted_at,@g297bb1aa_old_promotion_checkpoint_digest,@g297bb1aa_old_promotion_reserved_at,@g297bb1aa_old_settled_operation_id,@g297bb1aa_old_target_corpus_revision,@g297bb1aa_old_target_revision;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND NOT (NOT ((CONVERT(varbinary(max),@g297bb1aa_new_acquisition_generation)=CONVERT(varbinary(max),@g297bb1aa_old_acquisition_generation) OR (@g297bb1aa_new_acquisition_generation IS NULL AND @g297bb1aa_old_acquisition_generation IS NULL))) OR NOT ((CONVERT(varbinary(max),@g297bb1aa_new_last_acquired_at)=CONVERT(varbinary(max),@g297bb1aa_old_last_acquired_at) OR (@g297bb1aa_new_last_acquired_at IS NULL AND @g297bb1aa_old_last_acquired_at IS NULL)))) BEGIN GOTO g297bb1aa_continue; END;
    SELECT @g297bb1aa_valid=COUNT(*) WHERE
        NOT ((NOT ( @g297bb1aa_old_lifecycle_state IN ( 'active' , 'promotion_reserved' ) AND @g297bb1aa_new_lifecycle_state =
        @g297bb1aa_old_lifecycle_state AND @g297bb1aa_new_acquisition_generation = @g297bb1aa_old_acquisition_generation + 1 AND
        @g297bb1aa_new_last_acquired_at IS NOT NULL AND @g297bb1aa_new_checkpoint_revision = @g297bb1aa_old_checkpoint_revision AND
        @g297bb1aa_new_target_revision = @g297bb1aa_old_target_revision AND @g297bb1aa_new_target_corpus_revision = @g297bb1aa_old_target_corpus_revision
        AND @g297bb1aa_new_indexed_through_revision = @g297bb1aa_old_indexed_through_revision AND @g297bb1aa_new_coverage_state =
        @g297bb1aa_old_coverage_state AND ((@g297bb1aa_new_settled_operation_id IS NOT NULL AND @g297bb1aa_old_settled_operation_id IS NOT NULL
        AND (CASE WHEN CONVERT(varbinary(max),@g297bb1aa_new_settled_operation_id)=CONVERT(varbinary(max),@g297bb1aa_old_settled_operation_id) THEN 0 WHEN @g297bb1aa_new_settled_operation_id IS NULL OR @g297bb1aa_old_settled_operation_id IS NULL THEN NULL ELSE 1 END)=0) OR (@g297bb1aa_new_settled_operation_id
        IS NULL AND @g297bb1aa_old_settled_operation_id IS NULL)) AND ((@g297bb1aa_new_inflight_operation_id IS NOT NULL AND
        @g297bb1aa_old_inflight_operation_id IS NOT NULL AND
        (CASE WHEN CONVERT(varbinary(max),@g297bb1aa_new_inflight_operation_id)=CONVERT(varbinary(max),@g297bb1aa_old_inflight_operation_id) THEN 0 WHEN @g297bb1aa_new_inflight_operation_id IS NULL OR @g297bb1aa_old_inflight_operation_id IS NULL THEN NULL ELSE 1 END)=0) OR (@g297bb1aa_new_inflight_operation_id
        IS NULL AND @g297bb1aa_old_inflight_operation_id IS NULL)) AND ((@g297bb1aa_new_promotion_checkpoint_digest IS NOT NULL AND
        @g297bb1aa_old_promotion_checkpoint_digest IS NOT NULL AND
        @g297bb1aa_new_promotion_checkpoint_digest=@g297bb1aa_old_promotion_checkpoint_digest) OR (@g297bb1aa_new_promotion_checkpoint_digest IS
        NULL AND @g297bb1aa_old_promotion_checkpoint_digest IS NULL)) AND ((@g297bb1aa_new_promotion_reserved_at IS NOT NULL AND
        @g297bb1aa_old_promotion_reserved_at IS NOT NULL AND
        (CASE WHEN CONVERT(varbinary(max),@g297bb1aa_new_promotion_reserved_at)=CONVERT(varbinary(max),@g297bb1aa_old_promotion_reserved_at) THEN 0 WHEN @g297bb1aa_new_promotion_reserved_at IS NULL OR @g297bb1aa_old_promotion_reserved_at IS NULL THEN NULL ELSE 1 END)=0) OR (@g297bb1aa_new_promotion_reserved_at
        IS NULL AND @g297bb1aa_old_promotion_reserved_at IS NULL)) AND ((@g297bb1aa_new_promoted_at IS NOT NULL AND @g297bb1aa_old_promoted_at IS
        NOT NULL AND (CASE WHEN CONVERT(varbinary(max),@g297bb1aa_new_promoted_at)=CONVERT(varbinary(max),@g297bb1aa_old_promoted_at) THEN 0 WHEN @g297bb1aa_new_promoted_at IS NULL OR @g297bb1aa_old_promoted_at IS NULL THEN NULL ELSE 1 END)=0) OR (@g297bb1aa_new_promoted_at IS NULL AND
        @g297bb1aa_old_promoted_at IS NULL)) AND ((@g297bb1aa_new_invalidated_at IS NOT NULL AND @g297bb1aa_old_invalidated_at IS NOT NULL AND
        (CASE WHEN CONVERT(varbinary(max),@g297bb1aa_new_invalidated_at)=CONVERT(varbinary(max),@g297bb1aa_old_invalidated_at) THEN 0 WHEN @g297bb1aa_new_invalidated_at IS NULL OR @g297bb1aa_old_invalidated_at IS NULL THEN NULL ELSE 1 END)=0) OR (@g297bb1aa_new_invalidated_at IS NULL AND
        @g297bb1aa_old_invalidated_at IS NULL)) AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id = @g297bb1aa_old_job_id AND
        (CASE WHEN CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbinary(max),N'relevance.projection.host_local.v1') THEN 0 WHEN jobs.job_type IS NULL OR 'relevance.projection.host_local.v1' IS NULL THEN NULL ELSE 1 END)=0 AND jobs.state IN ( 'queued' ,
        'running' ) ) )));
    IF @g297bb1aa_valid<>1 BEGIN THROW 50030,'invalid host relevance projection acquisition',1; END;
 g297bb1aa_continue:
 FETCH NEXT FROM g297bb1aa_rows INTO @g297bb1aa_new_acquisition_generation,@g297bb1aa_new_checkpoint_revision,@g297bb1aa_new_coverage_state,@g297bb1aa_new_indexed_through_revision,@g297bb1aa_new_inflight_operation_id,@g297bb1aa_new_invalidated_at,@g297bb1aa_new_last_acquired_at,@g297bb1aa_new_lifecycle_state,@g297bb1aa_new_promoted_at,@g297bb1aa_new_promotion_checkpoint_digest,@g297bb1aa_new_promotion_reserved_at,@g297bb1aa_new_settled_operation_id,@g297bb1aa_new_target_corpus_revision,@g297bb1aa_new_target_revision,@g297bb1aa_old_acquisition_generation,@g297bb1aa_old_checkpoint_revision,@g297bb1aa_old_coverage_state,@g297bb1aa_old_indexed_through_revision,@g297bb1aa_old_inflight_operation_id,@g297bb1aa_old_invalidated_at,@g297bb1aa_old_job_id,@g297bb1aa_old_last_acquired_at,@g297bb1aa_old_lifecycle_state,@g297bb1aa_old_promoted_at,@g297bb1aa_old_promotion_checkpoint_digest,@g297bb1aa_old_promotion_reserved_at,@g297bb1aa_old_settled_operation_id,@g297bb1aa_old_target_corpus_revision,@g297bb1aa_old_target_revision;
 END;
 CLOSE g297bb1aa_rows;
 DEALLOCATE g297bb1aa_rows;
-- relevance_projection_checkpoint_guard
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g43a26b79_new_acquisition_generation BIGINT;
 DECLARE @g43a26b79_new_checkpoint_revision BIGINT;
 DECLARE @g43a26b79_new_coverage_state nvarchar(32);
 DECLARE @g43a26b79_new_indexed_through_revision BIGINT;
 DECLARE @g43a26b79_new_inflight_operation_id nvarchar(max);
 DECLARE @g43a26b79_new_lifecycle_state nvarchar(32);
 DECLARE @g43a26b79_new_provider_receipt_digest nvarchar(71);
 DECLARE @g43a26b79_new_settled_batch_digest nvarchar(71);
 DECLARE @g43a26b79_new_settled_operation_id nvarchar(max);
 DECLARE @g43a26b79_new_settled_operation_kind nvarchar(32);
 DECLARE @g43a26b79_new_target_corpus_revision BIGINT;
 DECLARE @g43a26b79_new_target_revision BIGINT;
 DECLARE @g43a26b79_old_acquisition_generation BIGINT;
 DECLARE @g43a26b79_old_checkpoint_revision BIGINT;
 DECLARE @g43a26b79_old_coverage_state nvarchar(32);
 DECLARE @g43a26b79_old_indexed_through_revision BIGINT;
 DECLARE @g43a26b79_old_inflight_batch_digest nvarchar(71);
 DECLARE @g43a26b79_old_inflight_operation_id nvarchar(max);
 DECLARE @g43a26b79_old_inflight_operation_kind nvarchar(32);
 DECLARE @g43a26b79_old_inflight_through_revision BIGINT;
 DECLARE @g43a26b79_old_job_id nvarchar(36);
 DECLARE @g43a26b79_old_lifecycle_state nvarchar(32);
 DECLARE @g43a26b79_old_provider_receipt_digest nvarchar(71);
 DECLARE @g43a26b79_old_settled_batch_digest nvarchar(71);
 DECLARE @g43a26b79_old_settled_operation_id nvarchar(max);
 DECLARE @g43a26b79_old_settled_operation_kind nvarchar(32);
 DECLARE @g43a26b79_old_target_corpus_revision BIGINT;
 DECLARE @g43a26b79_old_target_revision BIGINT;
 DECLARE @g43a26b79_valid BIGINT;
 DECLARE g43a26b79_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[acquisition_generation],i.[checkpoint_revision],i.[coverage_state],i.[indexed_through_revision],i.[inflight_operation_id],i.[lifecycle_state],i.[provider_receipt_digest],i.[settled_batch_digest],i.[settled_operation_id],i.[settled_operation_kind],i.[target_corpus_revision],i.[target_revision],d.[acquisition_generation],d.[checkpoint_revision],d.[coverage_state],d.[indexed_through_revision],d.[inflight_batch_digest],d.[inflight_operation_id],d.[inflight_operation_kind],d.[inflight_through_revision],d.[job_id],d.[lifecycle_state],d.[provider_receipt_digest],d.[settled_batch_digest],d.[settled_operation_id],d.[settled_operation_kind],d.[target_corpus_revision],d.[target_revision] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id]);
 OPEN g43a26b79_rows;
 FETCH NEXT FROM g43a26b79_rows INTO @g43a26b79_new_acquisition_generation,@g43a26b79_new_checkpoint_revision,@g43a26b79_new_coverage_state,@g43a26b79_new_indexed_through_revision,@g43a26b79_new_inflight_operation_id,@g43a26b79_new_lifecycle_state,@g43a26b79_new_provider_receipt_digest,@g43a26b79_new_settled_batch_digest,@g43a26b79_new_settled_operation_id,@g43a26b79_new_settled_operation_kind,@g43a26b79_new_target_corpus_revision,@g43a26b79_new_target_revision,@g43a26b79_old_acquisition_generation,@g43a26b79_old_checkpoint_revision,@g43a26b79_old_coverage_state,@g43a26b79_old_indexed_through_revision,@g43a26b79_old_inflight_batch_digest,@g43a26b79_old_inflight_operation_id,@g43a26b79_old_inflight_operation_kind,@g43a26b79_old_inflight_through_revision,@g43a26b79_old_job_id,@g43a26b79_old_lifecycle_state,@g43a26b79_old_provider_receipt_digest,@g43a26b79_old_settled_batch_digest,@g43a26b79_old_settled_operation_id,@g43a26b79_old_settled_operation_kind,@g43a26b79_old_target_corpus_revision,@g43a26b79_old_target_revision;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND NOT (NOT ((CONVERT(varbinary(max),@g43a26b79_new_checkpoint_revision)=CONVERT(varbinary(max),@g43a26b79_old_checkpoint_revision) OR (@g43a26b79_new_checkpoint_revision IS NULL AND @g43a26b79_old_checkpoint_revision IS NULL))) OR NOT ((CONVERT(varbinary(max),@g43a26b79_new_indexed_through_revision)=CONVERT(varbinary(max),@g43a26b79_old_indexed_through_revision) OR (@g43a26b79_new_indexed_through_revision IS NULL AND @g43a26b79_old_indexed_through_revision IS NULL))) OR NOT ((CONVERT(varbinary(max),@g43a26b79_new_coverage_state)=CONVERT(varbinary(max),@g43a26b79_old_coverage_state) OR (@g43a26b79_new_coverage_state IS NULL AND @g43a26b79_old_coverage_state IS NULL))) OR NOT ((CONVERT(varbinary(max),@g43a26b79_new_settled_operation_id)=CONVERT(varbinary(max),@g43a26b79_old_settled_operation_id) OR (@g43a26b79_new_settled_operation_id IS NULL AND @g43a26b79_old_settled_operation_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g43a26b79_new_settled_operation_kind)=CONVERT(varbinary(max),@g43a26b79_old_settled_operation_kind) OR (@g43a26b79_new_settled_operation_kind IS NULL AND @g43a26b79_old_settled_operation_kind IS NULL))) OR NOT ((CONVERT(varbinary(max),@g43a26b79_new_settled_batch_digest)=CONVERT(varbinary(max),@g43a26b79_old_settled_batch_digest) OR (@g43a26b79_new_settled_batch_digest IS NULL AND @g43a26b79_old_settled_batch_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g43a26b79_new_provider_receipt_digest)=CONVERT(varbinary(max),@g43a26b79_old_provider_receipt_digest) OR (@g43a26b79_new_provider_receipt_digest IS NULL AND @g43a26b79_old_provider_receipt_digest IS NULL)))) BEGIN GOTO g43a26b79_continue; END;
    SELECT @g43a26b79_valid=COUNT(*) WHERE
        NOT ((NOT ((@g43a26b79_new_checkpoint_revision IS NOT NULL AND @g43a26b79_old_checkpoint_revision IS NOT NULL AND
        @g43a26b79_new_checkpoint_revision=@g43a26b79_old_checkpoint_revision) OR (@g43a26b79_new_checkpoint_revision IS NULL AND
        @g43a26b79_old_checkpoint_revision IS NULL)) AND NOT ( @g43a26b79_old_lifecycle_state = 'active' AND @g43a26b79_new_lifecycle_state =
        @g43a26b79_old_lifecycle_state AND @g43a26b79_old_inflight_operation_id IS NOT NULL AND @g43a26b79_new_inflight_operation_id IS NULL AND
        @g43a26b79_new_acquisition_generation = @g43a26b79_old_acquisition_generation AND @g43a26b79_new_checkpoint_revision =
        @g43a26b79_old_checkpoint_revision + 1 AND @g43a26b79_new_target_revision = @g43a26b79_old_target_revision AND
        @g43a26b79_new_target_corpus_revision = @g43a26b79_old_target_corpus_revision AND @g43a26b79_new_indexed_through_revision =
        @g43a26b79_old_inflight_through_revision AND (CASE WHEN CONVERT(varbinary(max),@g43a26b79_new_settled_operation_id)=CONVERT(varbinary(max),@g43a26b79_old_inflight_operation_id) THEN 0 WHEN @g43a26b79_new_settled_operation_id IS NULL OR @g43a26b79_old_inflight_operation_id IS NULL THEN NULL ELSE 1 END)=0
        AND @g43a26b79_new_settled_operation_kind = @g43a26b79_old_inflight_operation_kind AND ((@g43a26b79_new_settled_batch_digest IS NOT NULL
        AND @g43a26b79_old_inflight_batch_digest IS NOT NULL AND @g43a26b79_new_settled_batch_digest=@g43a26b79_old_inflight_batch_digest) OR
        (@g43a26b79_new_settled_batch_digest IS NULL AND @g43a26b79_old_inflight_batch_digest IS NULL)) AND
        @g43a26b79_new_provider_receipt_digest IS NOT NULL AND ( ( @g43a26b79_old_inflight_operation_kind = 'finalize' AND
        @g43a26b79_new_coverage_state = 'partial' ) OR @g43a26b79_new_coverage_state = CASE WHEN @g43a26b79_new_indexed_through_revision =
        @g43a26b79_new_target_corpus_revision THEN 'complete' ELSE 'lagging' END ) AND EXISTS ( SELECT 1 FROM jobs WHERE
        jobs.id = @g43a26b79_old_job_id AND (CASE WHEN CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbinary(max),N'relevance.projection.host_local.v1') THEN 0 WHEN jobs.job_type IS NULL OR 'relevance.projection.host_local.v1' IS NULL THEN NULL ELSE 1 END)=0 AND
        jobs.state IN ( 'queued' , 'running' ) ) )));
    IF @g43a26b79_valid<>1 BEGIN THROW 50030,'invalid host relevance projection checkpoint transition',1; END;
 g43a26b79_continue:
 FETCH NEXT FROM g43a26b79_rows INTO @g43a26b79_new_acquisition_generation,@g43a26b79_new_checkpoint_revision,@g43a26b79_new_coverage_state,@g43a26b79_new_indexed_through_revision,@g43a26b79_new_inflight_operation_id,@g43a26b79_new_lifecycle_state,@g43a26b79_new_provider_receipt_digest,@g43a26b79_new_settled_batch_digest,@g43a26b79_new_settled_operation_id,@g43a26b79_new_settled_operation_kind,@g43a26b79_new_target_corpus_revision,@g43a26b79_new_target_revision,@g43a26b79_old_acquisition_generation,@g43a26b79_old_checkpoint_revision,@g43a26b79_old_coverage_state,@g43a26b79_old_indexed_through_revision,@g43a26b79_old_inflight_batch_digest,@g43a26b79_old_inflight_operation_id,@g43a26b79_old_inflight_operation_kind,@g43a26b79_old_inflight_through_revision,@g43a26b79_old_job_id,@g43a26b79_old_lifecycle_state,@g43a26b79_old_provider_receipt_digest,@g43a26b79_old_settled_batch_digest,@g43a26b79_old_settled_operation_id,@g43a26b79_old_settled_operation_kind,@g43a26b79_old_target_corpus_revision,@g43a26b79_old_target_revision;
 END;
 CLOSE g43a26b79_rows;
 DEALLOCATE g43a26b79_rows;
-- relevance_projection_identity_immutable
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g85d9cf6f_new_authorization_digest nvarchar(71);
 DECLARE @g85d9cf6f_new_authorization_json nvarchar(max);
 DECLARE @g85d9cf6f_new_coordination_sequence BIGINT;
 DECLARE @g85d9cf6f_new_created_at nvarchar(max);
 DECLARE @g85d9cf6f_new_job_id nvarchar(36);
 DECLARE @g85d9cf6f_new_maintenance_route_digest nvarchar(71);
 DECLARE @g85d9cf6f_new_operation_route_digest nvarchar(71);
 DECLARE @g85d9cf6f_new_provider_id nvarchar(max);
 DECLARE @g85d9cf6f_new_provider_plugin_id nvarchar(max);
 DECLARE @g85d9cf6f_new_provider_runtime_artifact_digest nvarchar(71);
 DECLARE @g85d9cf6f_new_source_authority_id nvarchar(max);
 DECLARE @g85d9cf6f_new_source_corpus_id nvarchar(max);
 DECLARE @g85d9cf6f_new_target_generation BIGINT;
 DECLARE @g85d9cf6f_new_target_generation_digest nvarchar(71);
 DECLARE @g85d9cf6f_old_authorization_digest nvarchar(71);
 DECLARE @g85d9cf6f_old_authorization_json nvarchar(max);
 DECLARE @g85d9cf6f_old_coordination_sequence BIGINT;
 DECLARE @g85d9cf6f_old_created_at nvarchar(max);
 DECLARE @g85d9cf6f_old_job_id nvarchar(36);
 DECLARE @g85d9cf6f_old_maintenance_route_digest nvarchar(71);
 DECLARE @g85d9cf6f_old_operation_route_digest nvarchar(71);
 DECLARE @g85d9cf6f_old_provider_id nvarchar(max);
 DECLARE @g85d9cf6f_old_provider_plugin_id nvarchar(max);
 DECLARE @g85d9cf6f_old_provider_runtime_artifact_digest nvarchar(71);
 DECLARE @g85d9cf6f_old_source_authority_id nvarchar(max);
 DECLARE @g85d9cf6f_old_source_corpus_id nvarchar(max);
 DECLARE @g85d9cf6f_old_target_generation BIGINT;
 DECLARE @g85d9cf6f_old_target_generation_digest nvarchar(71);
 DECLARE @g85d9cf6f_valid BIGINT;
 DECLARE g85d9cf6f_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[authorization_digest],i.[authorization_json],i.[coordination_sequence],i.[created_at],i.[job_id],i.[maintenance_route_digest],i.[operation_route_digest],i.[provider_id],i.[provider_plugin_id],i.[provider_runtime_artifact_digest],i.[source_authority_id],i.[source_corpus_id],i.[target_generation],i.[target_generation_digest],d.[authorization_digest],d.[authorization_json],d.[coordination_sequence],d.[created_at],d.[job_id],d.[maintenance_route_digest],d.[operation_route_digest],d.[provider_id],d.[provider_plugin_id],d.[provider_runtime_artifact_digest],d.[source_authority_id],d.[source_corpus_id],d.[target_generation],d.[target_generation_digest] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id]);
 OPEN g85d9cf6f_rows;
 FETCH NEXT FROM g85d9cf6f_rows INTO @g85d9cf6f_new_authorization_digest,@g85d9cf6f_new_authorization_json,@g85d9cf6f_new_coordination_sequence,@g85d9cf6f_new_created_at,@g85d9cf6f_new_job_id,@g85d9cf6f_new_maintenance_route_digest,@g85d9cf6f_new_operation_route_digest,@g85d9cf6f_new_provider_id,@g85d9cf6f_new_provider_plugin_id,@g85d9cf6f_new_provider_runtime_artifact_digest,@g85d9cf6f_new_source_authority_id,@g85d9cf6f_new_source_corpus_id,@g85d9cf6f_new_target_generation,@g85d9cf6f_new_target_generation_digest,@g85d9cf6f_old_authorization_digest,@g85d9cf6f_old_authorization_json,@g85d9cf6f_old_coordination_sequence,@g85d9cf6f_old_created_at,@g85d9cf6f_old_job_id,@g85d9cf6f_old_maintenance_route_digest,@g85d9cf6f_old_operation_route_digest,@g85d9cf6f_old_provider_id,@g85d9cf6f_old_provider_plugin_id,@g85d9cf6f_old_provider_runtime_artifact_digest,@g85d9cf6f_old_source_authority_id,@g85d9cf6f_old_source_corpus_id,@g85d9cf6f_old_target_generation,@g85d9cf6f_old_target_generation_digest;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND NOT (NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_coordination_sequence)=CONVERT(varbinary(max),@g85d9cf6f_old_coordination_sequence) OR (@g85d9cf6f_new_coordination_sequence IS NULL AND @g85d9cf6f_old_coordination_sequence IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_job_id)=CONVERT(varbinary(max),@g85d9cf6f_old_job_id) OR (@g85d9cf6f_new_job_id IS NULL AND @g85d9cf6f_old_job_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_authorization_json)=CONVERT(varbinary(max),@g85d9cf6f_old_authorization_json) OR (@g85d9cf6f_new_authorization_json IS NULL AND @g85d9cf6f_old_authorization_json IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_authorization_digest)=CONVERT(varbinary(max),@g85d9cf6f_old_authorization_digest) OR (@g85d9cf6f_new_authorization_digest IS NULL AND @g85d9cf6f_old_authorization_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_operation_route_digest)=CONVERT(varbinary(max),@g85d9cf6f_old_operation_route_digest) OR (@g85d9cf6f_new_operation_route_digest IS NULL AND @g85d9cf6f_old_operation_route_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_maintenance_route_digest)=CONVERT(varbinary(max),@g85d9cf6f_old_maintenance_route_digest) OR (@g85d9cf6f_new_maintenance_route_digest IS NULL AND @g85d9cf6f_old_maintenance_route_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_source_authority_id)=CONVERT(varbinary(max),@g85d9cf6f_old_source_authority_id) OR (@g85d9cf6f_new_source_authority_id IS NULL AND @g85d9cf6f_old_source_authority_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_source_corpus_id)=CONVERT(varbinary(max),@g85d9cf6f_old_source_corpus_id) OR (@g85d9cf6f_new_source_corpus_id IS NULL AND @g85d9cf6f_old_source_corpus_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_provider_id)=CONVERT(varbinary(max),@g85d9cf6f_old_provider_id) OR (@g85d9cf6f_new_provider_id IS NULL AND @g85d9cf6f_old_provider_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_provider_plugin_id)=CONVERT(varbinary(max),@g85d9cf6f_old_provider_plugin_id) OR (@g85d9cf6f_new_provider_plugin_id IS NULL AND @g85d9cf6f_old_provider_plugin_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_provider_runtime_artifact_digest)=CONVERT(varbinary(max),@g85d9cf6f_old_provider_runtime_artifact_digest) OR (@g85d9cf6f_new_provider_runtime_artifact_digest IS NULL AND @g85d9cf6f_old_provider_runtime_artifact_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_target_generation)=CONVERT(varbinary(max),@g85d9cf6f_old_target_generation) OR (@g85d9cf6f_new_target_generation IS NULL AND @g85d9cf6f_old_target_generation IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_target_generation_digest)=CONVERT(varbinary(max),@g85d9cf6f_old_target_generation_digest) OR (@g85d9cf6f_new_target_generation_digest IS NULL AND @g85d9cf6f_old_target_generation_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g85d9cf6f_new_created_at)=CONVERT(varbinary(max),@g85d9cf6f_old_created_at) OR (@g85d9cf6f_new_created_at IS NULL AND @g85d9cf6f_old_created_at IS NULL)))) BEGIN GOTO g85d9cf6f_continue; END;
    THROW 50030,'host relevance projection identity is immutable',1;
 g85d9cf6f_continue:
 FETCH NEXT FROM g85d9cf6f_rows INTO @g85d9cf6f_new_authorization_digest,@g85d9cf6f_new_authorization_json,@g85d9cf6f_new_coordination_sequence,@g85d9cf6f_new_created_at,@g85d9cf6f_new_job_id,@g85d9cf6f_new_maintenance_route_digest,@g85d9cf6f_new_operation_route_digest,@g85d9cf6f_new_provider_id,@g85d9cf6f_new_provider_plugin_id,@g85d9cf6f_new_provider_runtime_artifact_digest,@g85d9cf6f_new_source_authority_id,@g85d9cf6f_new_source_corpus_id,@g85d9cf6f_new_target_generation,@g85d9cf6f_new_target_generation_digest,@g85d9cf6f_old_authorization_digest,@g85d9cf6f_old_authorization_json,@g85d9cf6f_old_coordination_sequence,@g85d9cf6f_old_created_at,@g85d9cf6f_old_job_id,@g85d9cf6f_old_maintenance_route_digest,@g85d9cf6f_old_operation_route_digest,@g85d9cf6f_old_provider_id,@g85d9cf6f_old_provider_plugin_id,@g85d9cf6f_old_provider_runtime_artifact_digest,@g85d9cf6f_old_source_authority_id,@g85d9cf6f_old_source_corpus_id,@g85d9cf6f_old_target_generation,@g85d9cf6f_old_target_generation_digest;
 END;
 CLOSE g85d9cf6f_rows;
 DEALLOCATE g85d9cf6f_rows;
-- relevance_projection_lifecycle_guard
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g7ac8c314_new_invalidated_at nvarchar(max);
 DECLARE @g7ac8c314_new_lifecycle_state nvarchar(32);
 DECLARE @g7ac8c314_new_promoted_at nvarchar(max);
 DECLARE @g7ac8c314_new_promotion_checkpoint_digest nvarchar(71);
 DECLARE @g7ac8c314_new_promotion_corpus_revision BIGINT;
 DECLARE @g7ac8c314_new_promotion_ranking_descriptor_digest nvarchar(71);
 DECLARE @g7ac8c314_new_promotion_reserved_at nvarchar(max);
 DECLARE @g7ac8c314_new_readiness_state nvarchar(32);
 DECLARE @g7ac8c314_new_terminal_provider_outcome nvarchar(32);
 DECLARE @g7ac8c314_new_terminal_provider_outcome_digest nvarchar(71);
 DECLARE @g7ac8c314_old_coverage_state nvarchar(32);
 DECLARE @g7ac8c314_old_indexed_through_revision BIGINT;
 DECLARE @g7ac8c314_old_inflight_operation_id nvarchar(max);
 DECLARE @g7ac8c314_old_invalidated_at nvarchar(max);
 DECLARE @g7ac8c314_old_lifecycle_state nvarchar(32);
 DECLARE @g7ac8c314_old_promoted_at nvarchar(max);
 DECLARE @g7ac8c314_old_promotion_checkpoint_digest nvarchar(71);
 DECLARE @g7ac8c314_old_promotion_corpus_revision BIGINT;
 DECLARE @g7ac8c314_old_promotion_ranking_descriptor_digest nvarchar(71);
 DECLARE @g7ac8c314_old_promotion_reserved_at nvarchar(max);
 DECLARE @g7ac8c314_old_readiness_state nvarchar(32);
 DECLARE @g7ac8c314_old_settled_operation_kind nvarchar(32);
 DECLARE @g7ac8c314_old_target_corpus_revision BIGINT;
 DECLARE @g7ac8c314_old_terminal_provider_outcome nvarchar(32);
 DECLARE @g7ac8c314_old_terminal_provider_outcome_digest nvarchar(71);
 DECLARE @g7ac8c314_valid BIGINT;
 DECLARE g7ac8c314_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[invalidated_at],i.[lifecycle_state],i.[promoted_at],i.[promotion_checkpoint_digest],i.[promotion_corpus_revision],i.[promotion_ranking_descriptor_digest],i.[promotion_reserved_at],i.[readiness_state],i.[terminal_provider_outcome],i.[terminal_provider_outcome_digest],d.[coverage_state],d.[indexed_through_revision],d.[inflight_operation_id],d.[invalidated_at],d.[lifecycle_state],d.[promoted_at],d.[promotion_checkpoint_digest],d.[promotion_corpus_revision],d.[promotion_ranking_descriptor_digest],d.[promotion_reserved_at],d.[readiness_state],d.[settled_operation_kind],d.[target_corpus_revision],d.[terminal_provider_outcome],d.[terminal_provider_outcome_digest] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id]);
 OPEN g7ac8c314_rows;
 FETCH NEXT FROM g7ac8c314_rows INTO @g7ac8c314_new_invalidated_at,@g7ac8c314_new_lifecycle_state,@g7ac8c314_new_promoted_at,@g7ac8c314_new_promotion_checkpoint_digest,@g7ac8c314_new_promotion_corpus_revision,@g7ac8c314_new_promotion_ranking_descriptor_digest,@g7ac8c314_new_promotion_reserved_at,@g7ac8c314_new_readiness_state,@g7ac8c314_new_terminal_provider_outcome,@g7ac8c314_new_terminal_provider_outcome_digest,@g7ac8c314_old_coverage_state,@g7ac8c314_old_indexed_through_revision,@g7ac8c314_old_inflight_operation_id,@g7ac8c314_old_invalidated_at,@g7ac8c314_old_lifecycle_state,@g7ac8c314_old_promoted_at,@g7ac8c314_old_promotion_checkpoint_digest,@g7ac8c314_old_promotion_corpus_revision,@g7ac8c314_old_promotion_ranking_descriptor_digest,@g7ac8c314_old_promotion_reserved_at,@g7ac8c314_old_readiness_state,@g7ac8c314_old_settled_operation_kind,@g7ac8c314_old_target_corpus_revision,@g7ac8c314_old_terminal_provider_outcome,@g7ac8c314_old_terminal_provider_outcome_digest;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND NOT (NOT ((CONVERT(varbinary(max),@g7ac8c314_new_lifecycle_state)=CONVERT(varbinary(max),@g7ac8c314_old_lifecycle_state) OR (@g7ac8c314_new_lifecycle_state IS NULL AND @g7ac8c314_old_lifecycle_state IS NULL))) OR NOT ((CONVERT(varbinary(max),@g7ac8c314_new_readiness_state)=CONVERT(varbinary(max),@g7ac8c314_old_readiness_state) OR (@g7ac8c314_new_readiness_state IS NULL AND @g7ac8c314_old_readiness_state IS NULL))) OR NOT ((CONVERT(varbinary(max),@g7ac8c314_new_promotion_checkpoint_digest)=CONVERT(varbinary(max),@g7ac8c314_old_promotion_checkpoint_digest) OR (@g7ac8c314_new_promotion_checkpoint_digest IS NULL AND @g7ac8c314_old_promotion_checkpoint_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g7ac8c314_new_promotion_ranking_descriptor_digest)=CONVERT(varbinary(max),@g7ac8c314_old_promotion_ranking_descriptor_digest) OR (@g7ac8c314_new_promotion_ranking_descriptor_digest IS NULL AND @g7ac8c314_old_promotion_ranking_descriptor_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g7ac8c314_new_promotion_corpus_revision)=CONVERT(varbinary(max),@g7ac8c314_old_promotion_corpus_revision) OR (@g7ac8c314_new_promotion_corpus_revision IS NULL AND @g7ac8c314_old_promotion_corpus_revision IS NULL))) OR NOT ((CONVERT(varbinary(max),@g7ac8c314_new_promotion_reserved_at)=CONVERT(varbinary(max),@g7ac8c314_old_promotion_reserved_at) OR (@g7ac8c314_new_promotion_reserved_at IS NULL AND @g7ac8c314_old_promotion_reserved_at IS NULL))) OR NOT ((CONVERT(varbinary(max),@g7ac8c314_new_promoted_at)=CONVERT(varbinary(max),@g7ac8c314_old_promoted_at) OR (@g7ac8c314_new_promoted_at IS NULL AND @g7ac8c314_old_promoted_at IS NULL))) OR NOT ((CONVERT(varbinary(max),@g7ac8c314_new_invalidated_at)=CONVERT(varbinary(max),@g7ac8c314_old_invalidated_at) OR (@g7ac8c314_new_invalidated_at IS NULL AND @g7ac8c314_old_invalidated_at IS NULL))) OR NOT ((CONVERT(varbinary(max),@g7ac8c314_new_terminal_provider_outcome)=CONVERT(varbinary(max),@g7ac8c314_old_terminal_provider_outcome) OR (@g7ac8c314_new_terminal_provider_outcome IS NULL AND @g7ac8c314_old_terminal_provider_outcome IS NULL))) OR NOT ((CONVERT(varbinary(max),@g7ac8c314_new_terminal_provider_outcome_digest)=CONVERT(varbinary(max),@g7ac8c314_old_terminal_provider_outcome_digest) OR (@g7ac8c314_new_terminal_provider_outcome_digest IS NULL AND @g7ac8c314_old_terminal_provider_outcome_digest IS NULL)))) BEGIN GOTO g7ac8c314_continue; END;
    SELECT @g7ac8c314_valid=COUNT(*) WHERE
        NOT ((NOT ((@g7ac8c314_new_lifecycle_state IS NOT NULL AND @g7ac8c314_old_lifecycle_state IS NOT NULL AND
        @g7ac8c314_new_lifecycle_state=@g7ac8c314_old_lifecycle_state) OR (@g7ac8c314_new_lifecycle_state IS NULL AND @g7ac8c314_old_lifecycle_state IS
        NULL)) AND NOT ( ( @g7ac8c314_old_lifecycle_state = 'active' AND @g7ac8c314_new_lifecycle_state = 'promotion_reserved' AND
        @g7ac8c314_new_readiness_state = 'indexing' AND @g7ac8c314_new_promotion_checkpoint_digest IS NOT NULL AND
        @g7ac8c314_new_promotion_ranking_descriptor_digest IS NOT NULL AND @g7ac8c314_new_promotion_corpus_revision =
        @g7ac8c314_old_target_corpus_revision AND @g7ac8c314_new_promotion_reserved_at IS NOT NULL AND @g7ac8c314_new_promoted_at IS NULL AND
        @g7ac8c314_new_invalidated_at IS NULL AND ((@g7ac8c314_new_terminal_provider_outcome IS NOT NULL AND
        @g7ac8c314_old_terminal_provider_outcome IS NOT NULL AND
        @g7ac8c314_new_terminal_provider_outcome=@g7ac8c314_old_terminal_provider_outcome) OR (@g7ac8c314_new_terminal_provider_outcome IS NULL
        AND @g7ac8c314_old_terminal_provider_outcome IS NULL)) AND ((@g7ac8c314_new_terminal_provider_outcome_digest IS NOT NULL AND
        @g7ac8c314_old_terminal_provider_outcome_digest IS NOT NULL AND
        @g7ac8c314_new_terminal_provider_outcome_digest=@g7ac8c314_old_terminal_provider_outcome_digest) OR
        (@g7ac8c314_new_terminal_provider_outcome_digest IS NULL AND @g7ac8c314_old_terminal_provider_outcome_digest IS NULL)) AND
        @g7ac8c314_old_inflight_operation_id IS NULL AND @g7ac8c314_old_settled_operation_kind = 'finalize' AND @g7ac8c314_old_coverage_state =
        'complete' AND @g7ac8c314_old_indexed_through_revision = @g7ac8c314_old_target_corpus_revision ) OR ( @g7ac8c314_old_lifecycle_state =
        'promotion_reserved' AND @g7ac8c314_new_lifecycle_state = 'promoted' AND @g7ac8c314_new_readiness_state = 'ready' AND
        @g7ac8c314_new_promotion_checkpoint_digest = @g7ac8c314_old_promotion_checkpoint_digest AND
        @g7ac8c314_new_promotion_ranking_descriptor_digest = @g7ac8c314_old_promotion_ranking_descriptor_digest AND
        @g7ac8c314_new_promotion_corpus_revision = @g7ac8c314_old_promotion_corpus_revision AND
        (CASE WHEN CONVERT(varbinary(max),@g7ac8c314_new_promotion_reserved_at)=CONVERT(varbinary(max),@g7ac8c314_old_promotion_reserved_at) THEN 0 WHEN @g7ac8c314_new_promotion_reserved_at IS NULL OR @g7ac8c314_old_promotion_reserved_at IS NULL THEN NULL ELSE 1 END)=0 AND @g7ac8c314_new_promoted_at IS NOT NULL
        AND @g7ac8c314_new_invalidated_at IS NULL AND ((@g7ac8c314_new_terminal_provider_outcome IS NOT NULL AND
        @g7ac8c314_old_terminal_provider_outcome IS NOT NULL AND
        @g7ac8c314_new_terminal_provider_outcome=@g7ac8c314_old_terminal_provider_outcome) OR (@g7ac8c314_new_terminal_provider_outcome IS NULL
        AND @g7ac8c314_old_terminal_provider_outcome IS NULL)) AND ((@g7ac8c314_new_terminal_provider_outcome_digest IS NOT NULL AND
        @g7ac8c314_old_terminal_provider_outcome_digest IS NOT NULL AND
        @g7ac8c314_new_terminal_provider_outcome_digest=@g7ac8c314_old_terminal_provider_outcome_digest) OR
        (@g7ac8c314_new_terminal_provider_outcome_digest IS NULL AND @g7ac8c314_old_terminal_provider_outcome_digest IS NULL)) ) OR (
        @g7ac8c314_old_lifecycle_state IN ( 'active' , 'promotion_reserved' , 'promoted' ) AND @g7ac8c314_new_lifecycle_state =
        'invalidated' AND @g7ac8c314_new_readiness_state = 'unavailable' AND ((@g7ac8c314_new_promotion_checkpoint_digest IS NOT NULL
        AND @g7ac8c314_old_promotion_checkpoint_digest IS NOT NULL AND
        @g7ac8c314_new_promotion_checkpoint_digest=@g7ac8c314_old_promotion_checkpoint_digest) OR (@g7ac8c314_new_promotion_checkpoint_digest IS
        NULL AND @g7ac8c314_old_promotion_checkpoint_digest IS NULL)) AND ((@g7ac8c314_new_promotion_ranking_descriptor_digest IS NOT
        NULL AND @g7ac8c314_old_promotion_ranking_descriptor_digest IS NOT NULL AND
        @g7ac8c314_new_promotion_ranking_descriptor_digest=@g7ac8c314_old_promotion_ranking_descriptor_digest) OR
        (@g7ac8c314_new_promotion_ranking_descriptor_digest IS NULL AND @g7ac8c314_old_promotion_ranking_descriptor_digest IS NULL))
        AND ((@g7ac8c314_new_promotion_corpus_revision IS NOT NULL AND @g7ac8c314_old_promotion_corpus_revision IS NOT NULL AND
        @g7ac8c314_new_promotion_corpus_revision=@g7ac8c314_old_promotion_corpus_revision) OR (@g7ac8c314_new_promotion_corpus_revision IS NULL
        AND @g7ac8c314_old_promotion_corpus_revision IS NULL)) AND ((@g7ac8c314_new_promotion_reserved_at IS NOT NULL AND
        @g7ac8c314_old_promotion_reserved_at IS NOT NULL AND
        (CASE WHEN CONVERT(varbinary(max),@g7ac8c314_new_promotion_reserved_at)=CONVERT(varbinary(max),@g7ac8c314_old_promotion_reserved_at) THEN 0 WHEN @g7ac8c314_new_promotion_reserved_at IS NULL OR @g7ac8c314_old_promotion_reserved_at IS NULL THEN NULL ELSE 1 END)=0) OR (@g7ac8c314_new_promotion_reserved_at
        IS NULL AND @g7ac8c314_old_promotion_reserved_at IS NULL)) AND ((@g7ac8c314_new_promoted_at IS NOT NULL AND @g7ac8c314_old_promoted_at IS
        NOT NULL AND (CASE WHEN CONVERT(varbinary(max),@g7ac8c314_new_promoted_at)=CONVERT(varbinary(max),@g7ac8c314_old_promoted_at) THEN 0 WHEN @g7ac8c314_new_promoted_at IS NULL OR @g7ac8c314_old_promoted_at IS NULL THEN NULL ELSE 1 END)=0) OR (@g7ac8c314_new_promoted_at IS NULL AND
        @g7ac8c314_old_promoted_at IS NULL)) AND @g7ac8c314_new_invalidated_at IS NOT NULL AND ( ( ((@g7ac8c314_new_terminal_provider_outcome IS
        NOT NULL AND @g7ac8c314_old_terminal_provider_outcome IS NOT NULL AND
        @g7ac8c314_new_terminal_provider_outcome=@g7ac8c314_old_terminal_provider_outcome) OR (@g7ac8c314_new_terminal_provider_outcome IS NULL
        AND @g7ac8c314_old_terminal_provider_outcome IS NULL)) AND ((@g7ac8c314_new_terminal_provider_outcome_digest IS NOT NULL AND
        @g7ac8c314_old_terminal_provider_outcome_digest IS NOT NULL AND
        @g7ac8c314_new_terminal_provider_outcome_digest=@g7ac8c314_old_terminal_provider_outcome_digest) OR
        (@g7ac8c314_new_terminal_provider_outcome_digest IS NULL AND @g7ac8c314_old_terminal_provider_outcome_digest IS NULL)) AND
        @g7ac8c314_old_inflight_operation_id IS NULL ) OR ( @g7ac8c314_old_lifecycle_state = 'active' AND @g7ac8c314_old_inflight_operation_id IS
        NOT NULL AND @g7ac8c314_old_terminal_provider_outcome IS NULL AND @g7ac8c314_old_terminal_provider_outcome_digest IS NULL AND
        @g7ac8c314_new_terminal_provider_outcome = 'not_committed' AND @g7ac8c314_new_terminal_provider_outcome_digest IS NOT NULL ) )
        ) OR ( @g7ac8c314_old_lifecycle_state = 'active' AND @g7ac8c314_new_lifecycle_state = 'outcome_unknown' AND
        @g7ac8c314_new_readiness_state = 'unavailable' AND ((@g7ac8c314_new_promotion_checkpoint_digest IS NOT NULL AND
        @g7ac8c314_old_promotion_checkpoint_digest IS NOT NULL AND
        @g7ac8c314_new_promotion_checkpoint_digest=@g7ac8c314_old_promotion_checkpoint_digest) OR (@g7ac8c314_new_promotion_checkpoint_digest IS
        NULL AND @g7ac8c314_old_promotion_checkpoint_digest IS NULL)) AND ((@g7ac8c314_new_promotion_ranking_descriptor_digest IS NOT
        NULL AND @g7ac8c314_old_promotion_ranking_descriptor_digest IS NOT NULL AND
        @g7ac8c314_new_promotion_ranking_descriptor_digest=@g7ac8c314_old_promotion_ranking_descriptor_digest) OR
        (@g7ac8c314_new_promotion_ranking_descriptor_digest IS NULL AND @g7ac8c314_old_promotion_ranking_descriptor_digest IS NULL))
        AND ((@g7ac8c314_new_promotion_corpus_revision IS NOT NULL AND @g7ac8c314_old_promotion_corpus_revision IS NOT NULL AND
        @g7ac8c314_new_promotion_corpus_revision=@g7ac8c314_old_promotion_corpus_revision) OR (@g7ac8c314_new_promotion_corpus_revision IS NULL
        AND @g7ac8c314_old_promotion_corpus_revision IS NULL)) AND ((@g7ac8c314_new_promotion_reserved_at IS NOT NULL AND
        @g7ac8c314_old_promotion_reserved_at IS NOT NULL AND
        (CASE WHEN CONVERT(varbinary(max),@g7ac8c314_new_promotion_reserved_at)=CONVERT(varbinary(max),@g7ac8c314_old_promotion_reserved_at) THEN 0 WHEN @g7ac8c314_new_promotion_reserved_at IS NULL OR @g7ac8c314_old_promotion_reserved_at IS NULL THEN NULL ELSE 1 END)=0) OR (@g7ac8c314_new_promotion_reserved_at
        IS NULL AND @g7ac8c314_old_promotion_reserved_at IS NULL)) AND ((@g7ac8c314_new_promoted_at IS NOT NULL AND @g7ac8c314_old_promoted_at IS
        NOT NULL AND (CASE WHEN CONVERT(varbinary(max),@g7ac8c314_new_promoted_at)=CONVERT(varbinary(max),@g7ac8c314_old_promoted_at) THEN 0 WHEN @g7ac8c314_new_promoted_at IS NULL OR @g7ac8c314_old_promoted_at IS NULL THEN NULL ELSE 1 END)=0) OR (@g7ac8c314_new_promoted_at IS NULL AND
        @g7ac8c314_old_promoted_at IS NULL)) AND @g7ac8c314_new_invalidated_at IS NULL AND @g7ac8c314_old_inflight_operation_id IS NOT NULL AND
        @g7ac8c314_old_terminal_provider_outcome IS NULL AND @g7ac8c314_old_terminal_provider_outcome_digest IS NULL AND
        @g7ac8c314_new_terminal_provider_outcome = 'outcome_unknown' AND @g7ac8c314_new_terminal_provider_outcome_digest IS NOT NULL )
        )));
    IF @g7ac8c314_valid<>1 BEGIN THROW 50030,'invalid host relevance projection lifecycle transition',1; END;
 g7ac8c314_continue:
 FETCH NEXT FROM g7ac8c314_rows INTO @g7ac8c314_new_invalidated_at,@g7ac8c314_new_lifecycle_state,@g7ac8c314_new_promoted_at,@g7ac8c314_new_promotion_checkpoint_digest,@g7ac8c314_new_promotion_corpus_revision,@g7ac8c314_new_promotion_ranking_descriptor_digest,@g7ac8c314_new_promotion_reserved_at,@g7ac8c314_new_readiness_state,@g7ac8c314_new_terminal_provider_outcome,@g7ac8c314_new_terminal_provider_outcome_digest,@g7ac8c314_old_coverage_state,@g7ac8c314_old_indexed_through_revision,@g7ac8c314_old_inflight_operation_id,@g7ac8c314_old_invalidated_at,@g7ac8c314_old_lifecycle_state,@g7ac8c314_old_promoted_at,@g7ac8c314_old_promotion_checkpoint_digest,@g7ac8c314_old_promotion_corpus_revision,@g7ac8c314_old_promotion_ranking_descriptor_digest,@g7ac8c314_old_promotion_reserved_at,@g7ac8c314_old_readiness_state,@g7ac8c314_old_settled_operation_kind,@g7ac8c314_old_target_corpus_revision,@g7ac8c314_old_terminal_provider_outcome,@g7ac8c314_old_terminal_provider_outcome_digest;
 END;
 CLOSE g7ac8c314_rows;
 DEALLOCATE g7ac8c314_rows;
-- relevance_projection_lifecycle_only_guard
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g044a8950_new_checkpoint_revision BIGINT;
 DECLARE @g044a8950_new_invalidated_at nvarchar(max);
 DECLARE @g044a8950_new_lifecycle_state nvarchar(32);
 DECLARE @g044a8950_new_promoted_at nvarchar(max);
 DECLARE @g044a8950_new_promotion_checkpoint_digest nvarchar(71);
 DECLARE @g044a8950_new_promotion_corpus_revision BIGINT;
 DECLARE @g044a8950_new_promotion_ranking_descriptor_digest nvarchar(71);
 DECLARE @g044a8950_new_promotion_reserved_at nvarchar(max);
 DECLARE @g044a8950_new_readiness_state nvarchar(32);
 DECLARE @g044a8950_new_target_revision BIGINT;
 DECLARE @g044a8950_new_terminal_provider_outcome nvarchar(32);
 DECLARE @g044a8950_new_terminal_provider_outcome_digest nvarchar(71);
 DECLARE @g044a8950_old_checkpoint_revision BIGINT;
 DECLARE @g044a8950_old_invalidated_at nvarchar(max);
 DECLARE @g044a8950_old_lifecycle_state nvarchar(32);
 DECLARE @g044a8950_old_promoted_at nvarchar(max);
 DECLARE @g044a8950_old_promotion_checkpoint_digest nvarchar(71);
 DECLARE @g044a8950_old_promotion_corpus_revision BIGINT;
 DECLARE @g044a8950_old_promotion_ranking_descriptor_digest nvarchar(71);
 DECLARE @g044a8950_old_promotion_reserved_at nvarchar(max);
 DECLARE @g044a8950_old_readiness_state nvarchar(32);
 DECLARE @g044a8950_old_target_revision BIGINT;
 DECLARE @g044a8950_old_terminal_provider_outcome nvarchar(32);
 DECLARE @g044a8950_old_terminal_provider_outcome_digest nvarchar(71);
 DECLARE @g044a8950_valid BIGINT;
 DECLARE g044a8950_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[checkpoint_revision],i.[invalidated_at],i.[lifecycle_state],i.[promoted_at],i.[promotion_checkpoint_digest],i.[promotion_corpus_revision],i.[promotion_ranking_descriptor_digest],i.[promotion_reserved_at],i.[readiness_state],i.[target_revision],i.[terminal_provider_outcome],i.[terminal_provider_outcome_digest],d.[checkpoint_revision],d.[invalidated_at],d.[lifecycle_state],d.[promoted_at],d.[promotion_checkpoint_digest],d.[promotion_corpus_revision],d.[promotion_ranking_descriptor_digest],d.[promotion_reserved_at],d.[readiness_state],d.[target_revision],d.[terminal_provider_outcome],d.[terminal_provider_outcome_digest] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id]);
 OPEN g044a8950_rows;
 FETCH NEXT FROM g044a8950_rows INTO @g044a8950_new_checkpoint_revision,@g044a8950_new_invalidated_at,@g044a8950_new_lifecycle_state,@g044a8950_new_promoted_at,@g044a8950_new_promotion_checkpoint_digest,@g044a8950_new_promotion_corpus_revision,@g044a8950_new_promotion_ranking_descriptor_digest,@g044a8950_new_promotion_reserved_at,@g044a8950_new_readiness_state,@g044a8950_new_target_revision,@g044a8950_new_terminal_provider_outcome,@g044a8950_new_terminal_provider_outcome_digest,@g044a8950_old_checkpoint_revision,@g044a8950_old_invalidated_at,@g044a8950_old_lifecycle_state,@g044a8950_old_promoted_at,@g044a8950_old_promotion_checkpoint_digest,@g044a8950_old_promotion_corpus_revision,@g044a8950_old_promotion_ranking_descriptor_digest,@g044a8950_old_promotion_reserved_at,@g044a8950_old_readiness_state,@g044a8950_old_target_revision,@g044a8950_old_terminal_provider_outcome,@g044a8950_old_terminal_provider_outcome_digest;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND NOT (NOT ((CONVERT(varbinary(max),@g044a8950_new_readiness_state)=CONVERT(varbinary(max),@g044a8950_old_readiness_state) OR (@g044a8950_new_readiness_state IS NULL AND @g044a8950_old_readiness_state IS NULL))) OR NOT ((CONVERT(varbinary(max),@g044a8950_new_promotion_checkpoint_digest)=CONVERT(varbinary(max),@g044a8950_old_promotion_checkpoint_digest) OR (@g044a8950_new_promotion_checkpoint_digest IS NULL AND @g044a8950_old_promotion_checkpoint_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g044a8950_new_promotion_ranking_descriptor_digest)=CONVERT(varbinary(max),@g044a8950_old_promotion_ranking_descriptor_digest) OR (@g044a8950_new_promotion_ranking_descriptor_digest IS NULL AND @g044a8950_old_promotion_ranking_descriptor_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g044a8950_new_promotion_corpus_revision)=CONVERT(varbinary(max),@g044a8950_old_promotion_corpus_revision) OR (@g044a8950_new_promotion_corpus_revision IS NULL AND @g044a8950_old_promotion_corpus_revision IS NULL))) OR NOT ((CONVERT(varbinary(max),@g044a8950_new_promotion_reserved_at)=CONVERT(varbinary(max),@g044a8950_old_promotion_reserved_at) OR (@g044a8950_new_promotion_reserved_at IS NULL AND @g044a8950_old_promotion_reserved_at IS NULL))) OR NOT ((CONVERT(varbinary(max),@g044a8950_new_promoted_at)=CONVERT(varbinary(max),@g044a8950_old_promoted_at) OR (@g044a8950_new_promoted_at IS NULL AND @g044a8950_old_promoted_at IS NULL))) OR NOT ((CONVERT(varbinary(max),@g044a8950_new_invalidated_at)=CONVERT(varbinary(max),@g044a8950_old_invalidated_at) OR (@g044a8950_new_invalidated_at IS NULL AND @g044a8950_old_invalidated_at IS NULL))) OR NOT ((CONVERT(varbinary(max),@g044a8950_new_terminal_provider_outcome)=CONVERT(varbinary(max),@g044a8950_old_terminal_provider_outcome) OR (@g044a8950_new_terminal_provider_outcome IS NULL AND @g044a8950_old_terminal_provider_outcome IS NULL))) OR NOT ((CONVERT(varbinary(max),@g044a8950_new_terminal_provider_outcome_digest)=CONVERT(varbinary(max),@g044a8950_old_terminal_provider_outcome_digest) OR (@g044a8950_new_terminal_provider_outcome_digest IS NULL AND @g044a8950_old_terminal_provider_outcome_digest IS NULL)))) BEGIN GOTO g044a8950_continue; END;
    SELECT @g044a8950_valid=COUNT(*) WHERE
        NOT ((@g044a8950_new_lifecycle_state = @g044a8950_old_lifecycle_state AND ( NOT ((@g044a8950_new_readiness_state IS NOT NULL AND
        @g044a8950_old_readiness_state IS NOT NULL AND @g044a8950_new_readiness_state=@g044a8950_old_readiness_state) OR (@g044a8950_new_readiness_state IS
        NULL AND @g044a8950_old_readiness_state IS NULL)) OR NOT ((@g044a8950_new_promotion_checkpoint_digest IS NOT NULL AND
        @g044a8950_old_promotion_checkpoint_digest IS NOT NULL AND
        @g044a8950_new_promotion_checkpoint_digest=@g044a8950_old_promotion_checkpoint_digest) OR (@g044a8950_new_promotion_checkpoint_digest IS
        NULL AND @g044a8950_old_promotion_checkpoint_digest IS NULL)) OR NOT ((@g044a8950_new_promotion_ranking_descriptor_digest IS
        NOT NULL AND @g044a8950_old_promotion_ranking_descriptor_digest IS NOT NULL AND
        @g044a8950_new_promotion_ranking_descriptor_digest=@g044a8950_old_promotion_ranking_descriptor_digest) OR
        (@g044a8950_new_promotion_ranking_descriptor_digest IS NULL AND @g044a8950_old_promotion_ranking_descriptor_digest IS NULL)) OR
        NOT ((@g044a8950_new_promotion_corpus_revision IS NOT NULL AND @g044a8950_old_promotion_corpus_revision IS NOT NULL AND
        @g044a8950_new_promotion_corpus_revision=@g044a8950_old_promotion_corpus_revision) OR (@g044a8950_new_promotion_corpus_revision IS NULL
        AND @g044a8950_old_promotion_corpus_revision IS NULL)) OR NOT ((@g044a8950_new_promotion_reserved_at IS NOT NULL AND
        @g044a8950_old_promotion_reserved_at IS NOT NULL AND
        (CASE WHEN CONVERT(varbinary(max),@g044a8950_new_promotion_reserved_at)=CONVERT(varbinary(max),@g044a8950_old_promotion_reserved_at) THEN 0 WHEN @g044a8950_new_promotion_reserved_at IS NULL OR @g044a8950_old_promotion_reserved_at IS NULL THEN NULL ELSE 1 END)=0) OR (@g044a8950_new_promotion_reserved_at
        IS NULL AND @g044a8950_old_promotion_reserved_at IS NULL)) OR NOT ((@g044a8950_new_promoted_at IS NOT NULL AND @g044a8950_old_promoted_at
        IS NOT NULL AND (CASE WHEN CONVERT(varbinary(max),@g044a8950_new_promoted_at)=CONVERT(varbinary(max),@g044a8950_old_promoted_at) THEN 0 WHEN @g044a8950_new_promoted_at IS NULL OR @g044a8950_old_promoted_at IS NULL THEN NULL ELSE 1 END)=0) OR (@g044a8950_new_promoted_at IS NULL AND
        @g044a8950_old_promoted_at IS NULL)) OR NOT ((@g044a8950_new_invalidated_at IS NOT NULL AND @g044a8950_old_invalidated_at IS NOT NULL AND
        (CASE WHEN CONVERT(varbinary(max),@g044a8950_new_invalidated_at)=CONVERT(varbinary(max),@g044a8950_old_invalidated_at) THEN 0 WHEN @g044a8950_new_invalidated_at IS NULL OR @g044a8950_old_invalidated_at IS NULL THEN NULL ELSE 1 END)=0) OR (@g044a8950_new_invalidated_at IS NULL AND
        @g044a8950_old_invalidated_at IS NULL)) OR NOT ((@g044a8950_new_terminal_provider_outcome IS NOT NULL AND
        @g044a8950_old_terminal_provider_outcome IS NOT NULL AND
        @g044a8950_new_terminal_provider_outcome=@g044a8950_old_terminal_provider_outcome) OR (@g044a8950_new_terminal_provider_outcome IS NULL
        AND @g044a8950_old_terminal_provider_outcome IS NULL)) OR NOT ((@g044a8950_new_terminal_provider_outcome_digest IS NOT NULL AND
        @g044a8950_old_terminal_provider_outcome_digest IS NOT NULL AND
        @g044a8950_new_terminal_provider_outcome_digest=@g044a8950_old_terminal_provider_outcome_digest) OR
        (@g044a8950_new_terminal_provider_outcome_digest IS NULL AND @g044a8950_old_terminal_provider_outcome_digest IS NULL)) ) AND
        @g044a8950_new_target_revision = @g044a8950_old_target_revision AND @g044a8950_new_checkpoint_revision = @g044a8950_old_checkpoint_revision));
    IF @g044a8950_valid<>1 BEGIN THROW 50030,'host relevance projection lifecycle proof is write-once',1; END;
 g044a8950_continue:
 FETCH NEXT FROM g044a8950_rows INTO @g044a8950_new_checkpoint_revision,@g044a8950_new_invalidated_at,@g044a8950_new_lifecycle_state,@g044a8950_new_promoted_at,@g044a8950_new_promotion_checkpoint_digest,@g044a8950_new_promotion_corpus_revision,@g044a8950_new_promotion_ranking_descriptor_digest,@g044a8950_new_promotion_reserved_at,@g044a8950_new_readiness_state,@g044a8950_new_target_revision,@g044a8950_new_terminal_provider_outcome,@g044a8950_new_terminal_provider_outcome_digest,@g044a8950_old_checkpoint_revision,@g044a8950_old_invalidated_at,@g044a8950_old_lifecycle_state,@g044a8950_old_promoted_at,@g044a8950_old_promotion_checkpoint_digest,@g044a8950_old_promotion_corpus_revision,@g044a8950_old_promotion_ranking_descriptor_digest,@g044a8950_old_promotion_reserved_at,@g044a8950_old_readiness_state,@g044a8950_old_target_revision,@g044a8950_old_terminal_provider_outcome,@g044a8950_old_terminal_provider_outcome_digest;
 END;
 CLOSE g044a8950_rows;
 DEALLOCATE g044a8950_rows;
-- relevance_projection_operation_guard
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g68fd0d88_new_acquisition_generation BIGINT;
 DECLARE @g68fd0d88_new_checkpoint_revision BIGINT;
 DECLARE @g68fd0d88_new_indexed_through_revision BIGINT;
 DECLARE @g68fd0d88_new_inflight_base_generation_digest nvarchar(71);
 DECLARE @g68fd0d88_new_inflight_batch_digest nvarchar(71);
 DECLARE @g68fd0d88_new_inflight_from_revision BIGINT;
 DECLARE @g68fd0d88_new_inflight_opened_at nvarchar(max);
 DECLARE @g68fd0d88_new_inflight_opening_acquisition_generation BIGINT;
 DECLARE @g68fd0d88_new_inflight_opening_checkpoint_revision BIGINT;
 DECLARE @g68fd0d88_new_inflight_opening_target_revision BIGINT;
 DECLARE @g68fd0d88_new_inflight_operation_id nvarchar(max);
 DECLARE @g68fd0d88_new_inflight_operation_kind nvarchar(32);
 DECLARE @g68fd0d88_new_inflight_target_corpus_revision BIGINT;
 DECLARE @g68fd0d88_new_inflight_target_generation_digest nvarchar(71);
 DECLARE @g68fd0d88_new_inflight_through_revision BIGINT;
 DECLARE @g68fd0d88_new_lifecycle_state nvarchar(32);
 DECLARE @g68fd0d88_new_promotion_checkpoint_digest nvarchar(71);
 DECLARE @g68fd0d88_new_provider_receipt_digest nvarchar(71);
 DECLARE @g68fd0d88_new_settled_batch_digest nvarchar(71);
 DECLARE @g68fd0d88_new_settled_operation_id nvarchar(max);
 DECLARE @g68fd0d88_new_settled_operation_kind nvarchar(32);
 DECLARE @g68fd0d88_new_target_corpus_revision BIGINT;
 DECLARE @g68fd0d88_new_target_revision BIGINT;
 DECLARE @g68fd0d88_old_acquisition_generation BIGINT;
 DECLARE @g68fd0d88_old_checkpoint_revision BIGINT;
 DECLARE @g68fd0d88_old_indexed_through_revision BIGINT;
 DECLARE @g68fd0d88_old_inflight_base_generation_digest nvarchar(71);
 DECLARE @g68fd0d88_old_inflight_batch_digest nvarchar(71);
 DECLARE @g68fd0d88_old_inflight_from_revision BIGINT;
 DECLARE @g68fd0d88_old_inflight_opened_at nvarchar(max);
 DECLARE @g68fd0d88_old_inflight_opening_acquisition_generation BIGINT;
 DECLARE @g68fd0d88_old_inflight_opening_checkpoint_revision BIGINT;
 DECLARE @g68fd0d88_old_inflight_opening_target_revision BIGINT;
 DECLARE @g68fd0d88_old_inflight_operation_id nvarchar(max);
 DECLARE @g68fd0d88_old_inflight_operation_kind nvarchar(32);
 DECLARE @g68fd0d88_old_inflight_target_corpus_revision BIGINT;
 DECLARE @g68fd0d88_old_inflight_target_generation_digest nvarchar(71);
 DECLARE @g68fd0d88_old_inflight_through_revision BIGINT;
 DECLARE @g68fd0d88_old_job_id nvarchar(36);
 DECLARE @g68fd0d88_old_lifecycle_state nvarchar(32);
 DECLARE @g68fd0d88_old_settled_operation_id nvarchar(max);
 DECLARE @g68fd0d88_old_target_corpus_revision BIGINT;
 DECLARE @g68fd0d88_old_target_revision BIGINT;
 DECLARE @g68fd0d88_valid BIGINT;
 DECLARE g68fd0d88_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[acquisition_generation],i.[checkpoint_revision],i.[indexed_through_revision],i.[inflight_base_generation_digest],i.[inflight_batch_digest],i.[inflight_from_revision],i.[inflight_opened_at],i.[inflight_opening_acquisition_generation],i.[inflight_opening_checkpoint_revision],i.[inflight_opening_target_revision],i.[inflight_operation_id],i.[inflight_operation_kind],i.[inflight_target_corpus_revision],i.[inflight_target_generation_digest],i.[inflight_through_revision],i.[lifecycle_state],i.[promotion_checkpoint_digest],i.[provider_receipt_digest],i.[settled_batch_digest],i.[settled_operation_id],i.[settled_operation_kind],i.[target_corpus_revision],i.[target_revision],d.[acquisition_generation],d.[checkpoint_revision],d.[indexed_through_revision],d.[inflight_base_generation_digest],d.[inflight_batch_digest],d.[inflight_from_revision],d.[inflight_opened_at],d.[inflight_opening_acquisition_generation],d.[inflight_opening_checkpoint_revision],d.[inflight_opening_target_revision],d.[inflight_operation_id],d.[inflight_operation_kind],d.[inflight_target_corpus_revision],d.[inflight_target_generation_digest],d.[inflight_through_revision],d.[job_id],d.[lifecycle_state],d.[settled_operation_id],d.[target_corpus_revision],d.[target_revision] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id]);
 OPEN g68fd0d88_rows;
 FETCH NEXT FROM g68fd0d88_rows INTO @g68fd0d88_new_acquisition_generation,@g68fd0d88_new_checkpoint_revision,@g68fd0d88_new_indexed_through_revision,@g68fd0d88_new_inflight_base_generation_digest,@g68fd0d88_new_inflight_batch_digest,@g68fd0d88_new_inflight_from_revision,@g68fd0d88_new_inflight_opened_at,@g68fd0d88_new_inflight_opening_acquisition_generation,@g68fd0d88_new_inflight_opening_checkpoint_revision,@g68fd0d88_new_inflight_opening_target_revision,@g68fd0d88_new_inflight_operation_id,@g68fd0d88_new_inflight_operation_kind,@g68fd0d88_new_inflight_target_corpus_revision,@g68fd0d88_new_inflight_target_generation_digest,@g68fd0d88_new_inflight_through_revision,@g68fd0d88_new_lifecycle_state,@g68fd0d88_new_promotion_checkpoint_digest,@g68fd0d88_new_provider_receipt_digest,@g68fd0d88_new_settled_batch_digest,@g68fd0d88_new_settled_operation_id,@g68fd0d88_new_settled_operation_kind,@g68fd0d88_new_target_corpus_revision,@g68fd0d88_new_target_revision,@g68fd0d88_old_acquisition_generation,@g68fd0d88_old_checkpoint_revision,@g68fd0d88_old_indexed_through_revision,@g68fd0d88_old_inflight_base_generation_digest,@g68fd0d88_old_inflight_batch_digest,@g68fd0d88_old_inflight_from_revision,@g68fd0d88_old_inflight_opened_at,@g68fd0d88_old_inflight_opening_acquisition_generation,@g68fd0d88_old_inflight_opening_checkpoint_revision,@g68fd0d88_old_inflight_opening_target_revision,@g68fd0d88_old_inflight_operation_id,@g68fd0d88_old_inflight_operation_kind,@g68fd0d88_old_inflight_target_corpus_revision,@g68fd0d88_old_inflight_target_generation_digest,@g68fd0d88_old_inflight_through_revision,@g68fd0d88_old_job_id,@g68fd0d88_old_lifecycle_state,@g68fd0d88_old_settled_operation_id,@g68fd0d88_old_target_corpus_revision,@g68fd0d88_old_target_revision;
 WHILE @@FETCH_STATUS=0 BEGIN


    IF 1=1 AND NOT (NOT ((CONVERT(varbinary(max),@g68fd0d88_new_inflight_operation_id)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_operation_id) OR (@g68fd0d88_new_inflight_operation_id IS NULL AND @g68fd0d88_old_inflight_operation_id IS NULL))) OR NOT ((CONVERT(varbinary(max),@g68fd0d88_new_inflight_operation_kind)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_operation_kind) OR (@g68fd0d88_new_inflight_operation_kind IS NULL AND @g68fd0d88_old_inflight_operation_kind IS NULL))) OR NOT ((CONVERT(varbinary(max),@g68fd0d88_new_inflight_opening_acquisition_generation)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_opening_acquisition_generation) OR (@g68fd0d88_new_inflight_opening_acquisition_generation IS NULL AND @g68fd0d88_old_inflight_opening_acquisition_generation IS NULL))) OR NOT ((CONVERT(varbinary(max),@g68fd0d88_new_inflight_opening_checkpoint_revision)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_opening_checkpoint_revision) OR (@g68fd0d88_new_inflight_opening_checkpoint_revision IS NULL AND @g68fd0d88_old_inflight_opening_checkpoint_revision IS NULL))) OR NOT ((CONVERT(varbinary(max),@g68fd0d88_new_inflight_opening_target_revision)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_opening_target_revision) OR (@g68fd0d88_new_inflight_opening_target_revision IS NULL AND @g68fd0d88_old_inflight_opening_target_revision IS NULL))) OR NOT ((CONVERT(varbinary(max),@g68fd0d88_new_inflight_target_generation_digest)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_target_generation_digest) OR (@g68fd0d88_new_inflight_target_generation_digest IS NULL AND @g68fd0d88_old_inflight_target_generation_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g68fd0d88_new_inflight_base_generation_digest)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_base_generation_digest) OR (@g68fd0d88_new_inflight_base_generation_digest IS NULL AND @g68fd0d88_old_inflight_base_generation_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g68fd0d88_new_inflight_target_corpus_revision)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_target_corpus_revision) OR (@g68fd0d88_new_inflight_target_corpus_revision IS NULL AND @g68fd0d88_old_inflight_target_corpus_revision IS NULL))) OR NOT ((CONVERT(varbinary(max),@g68fd0d88_new_inflight_from_revision)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_from_revision) OR (@g68fd0d88_new_inflight_from_revision IS NULL AND @g68fd0d88_old_inflight_from_revision IS NULL))) OR NOT ((CONVERT(varbinary(max),@g68fd0d88_new_inflight_through_revision)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_through_revision) OR (@g68fd0d88_new_inflight_through_revision IS NULL AND @g68fd0d88_old_inflight_through_revision IS NULL))) OR NOT ((CONVERT(varbinary(max),@g68fd0d88_new_inflight_batch_digest)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_batch_digest) OR (@g68fd0d88_new_inflight_batch_digest IS NULL AND @g68fd0d88_old_inflight_batch_digest IS NULL))) OR NOT ((CONVERT(varbinary(max),@g68fd0d88_new_inflight_opened_at)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_opened_at) OR (@g68fd0d88_new_inflight_opened_at IS NULL AND @g68fd0d88_old_inflight_opened_at IS NULL)))) BEGIN GOTO g68fd0d88_continue; END;
    SELECT @g68fd0d88_valid=COUNT(*) WHERE
        NOT ((NOT ( ( @g68fd0d88_old_inflight_operation_id IS NULL AND @g68fd0d88_new_inflight_operation_id IS NOT NULL AND
        @g68fd0d88_old_lifecycle_state = 'active' AND @g68fd0d88_new_lifecycle_state = @g68fd0d88_old_lifecycle_state AND
        @g68fd0d88_new_acquisition_generation = @g68fd0d88_old_acquisition_generation AND @g68fd0d88_new_checkpoint_revision =
        @g68fd0d88_old_checkpoint_revision AND @g68fd0d88_new_target_revision = @g68fd0d88_old_target_revision AND @g68fd0d88_new_target_corpus_revision =
        @g68fd0d88_old_target_corpus_revision AND @g68fd0d88_new_indexed_through_revision = @g68fd0d88_old_indexed_through_revision AND
        ((@g68fd0d88_new_settled_operation_id IS NOT NULL AND @g68fd0d88_old_settled_operation_id IS NOT NULL AND
        (CASE WHEN CONVERT(varbinary(max),@g68fd0d88_new_settled_operation_id)=CONVERT(varbinary(max),@g68fd0d88_old_settled_operation_id) THEN 0 WHEN @g68fd0d88_new_settled_operation_id IS NULL OR @g68fd0d88_old_settled_operation_id IS NULL THEN NULL ELSE 1 END)=0) OR (@g68fd0d88_new_settled_operation_id IS
        NULL AND @g68fd0d88_old_settled_operation_id IS NULL)) AND @g68fd0d88_new_promotion_checkpoint_digest IS NULL AND
        @g68fd0d88_new_inflight_opening_acquisition_generation = @g68fd0d88_old_acquisition_generation AND
        @g68fd0d88_new_inflight_opening_checkpoint_revision = @g68fd0d88_old_checkpoint_revision AND
        @g68fd0d88_new_inflight_opening_target_revision = @g68fd0d88_old_target_revision AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id
        = @g68fd0d88_old_job_id AND (CASE WHEN CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbinary(max),N'relevance.projection.host_local.v1') THEN 0 WHEN jobs.job_type IS NULL OR 'relevance.projection.host_local.v1' IS NULL THEN NULL ELSE 1 END)=0 AND jobs.state
        IN ( 'queued' , 'running' ) ) ) OR ( @g68fd0d88_old_inflight_operation_id IS NOT NULL AND @g68fd0d88_new_inflight_operation_id
        IS NULL AND @g68fd0d88_old_lifecycle_state = 'active' AND @g68fd0d88_new_lifecycle_state = @g68fd0d88_old_lifecycle_state AND
        @g68fd0d88_new_acquisition_generation = @g68fd0d88_old_acquisition_generation AND @g68fd0d88_new_checkpoint_revision =
        @g68fd0d88_old_checkpoint_revision + 1 AND @g68fd0d88_new_target_revision = @g68fd0d88_old_target_revision AND
        @g68fd0d88_new_target_corpus_revision = @g68fd0d88_old_target_corpus_revision AND
        (CASE WHEN CONVERT(varbinary(max),@g68fd0d88_new_settled_operation_id)=CONVERT(varbinary(max),@g68fd0d88_old_inflight_operation_id) THEN 0 WHEN @g68fd0d88_new_settled_operation_id IS NULL OR @g68fd0d88_old_inflight_operation_id IS NULL THEN NULL ELSE 1 END)=0 AND @g68fd0d88_new_settled_operation_kind =
        @g68fd0d88_old_inflight_operation_kind AND ((@g68fd0d88_new_settled_batch_digest IS NOT NULL AND @g68fd0d88_old_inflight_batch_digest IS
        NOT NULL AND @g68fd0d88_new_settled_batch_digest=@g68fd0d88_old_inflight_batch_digest) OR (@g68fd0d88_new_settled_batch_digest IS NULL
        AND @g68fd0d88_old_inflight_batch_digest IS NULL)) AND @g68fd0d88_new_provider_receipt_digest IS NOT NULL ) )));
    IF @g68fd0d88_valid<>1 BEGIN THROW 50030,'invalid host relevance projection operation transition',1; END;
 g68fd0d88_continue:
 FETCH NEXT FROM g68fd0d88_rows INTO @g68fd0d88_new_acquisition_generation,@g68fd0d88_new_checkpoint_revision,@g68fd0d88_new_indexed_through_revision,@g68fd0d88_new_inflight_base_generation_digest,@g68fd0d88_new_inflight_batch_digest,@g68fd0d88_new_inflight_from_revision,@g68fd0d88_new_inflight_opened_at,@g68fd0d88_new_inflight_opening_acquisition_generation,@g68fd0d88_new_inflight_opening_checkpoint_revision,@g68fd0d88_new_inflight_opening_target_revision,@g68fd0d88_new_inflight_operation_id,@g68fd0d88_new_inflight_operation_kind,@g68fd0d88_new_inflight_target_corpus_revision,@g68fd0d88_new_inflight_target_generation_digest,@g68fd0d88_new_inflight_through_revision,@g68fd0d88_new_lifecycle_state,@g68fd0d88_new_promotion_checkpoint_digest,@g68fd0d88_new_provider_receipt_digest,@g68fd0d88_new_settled_batch_digest,@g68fd0d88_new_settled_operation_id,@g68fd0d88_new_settled_operation_kind,@g68fd0d88_new_target_corpus_revision,@g68fd0d88_new_target_revision,@g68fd0d88_old_acquisition_generation,@g68fd0d88_old_checkpoint_revision,@g68fd0d88_old_indexed_through_revision,@g68fd0d88_old_inflight_base_generation_digest,@g68fd0d88_old_inflight_batch_digest,@g68fd0d88_old_inflight_from_revision,@g68fd0d88_old_inflight_opened_at,@g68fd0d88_old_inflight_opening_acquisition_generation,@g68fd0d88_old_inflight_opening_checkpoint_revision,@g68fd0d88_old_inflight_opening_target_revision,@g68fd0d88_old_inflight_operation_id,@g68fd0d88_old_inflight_operation_kind,@g68fd0d88_old_inflight_target_corpus_revision,@g68fd0d88_old_inflight_target_generation_digest,@g68fd0d88_old_inflight_through_revision,@g68fd0d88_old_job_id,@g68fd0d88_old_lifecycle_state,@g68fd0d88_old_settled_operation_id,@g68fd0d88_old_target_corpus_revision,@g68fd0d88_old_target_revision;
 END;
 CLOSE g68fd0d88_rows;
 DEALLOCATE g68fd0d88_rows;
-- relevance_projection_target_guard
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @gf33ff0d8_new_checkpoint_revision BIGINT;
 DECLARE @gf33ff0d8_new_coverage_state nvarchar(32);
 DECLARE @gf33ff0d8_new_indexed_through_revision BIGINT;
 DECLARE @gf33ff0d8_new_inflight_operation_id nvarchar(max);
 DECLARE @gf33ff0d8_new_invalidated_at nvarchar(max);
 DECLARE @gf33ff0d8_new_lifecycle_state nvarchar(32);
 DECLARE @gf33ff0d8_new_promoted_at nvarchar(max);
 DECLARE @gf33ff0d8_new_promotion_checkpoint_digest nvarchar(71);
 DECLARE @gf33ff0d8_new_readiness_state nvarchar(32);
 DECLARE @gf33ff0d8_new_settled_operation_id nvarchar(max);
 DECLARE @gf33ff0d8_new_target_corpus_revision BIGINT;
 DECLARE @gf33ff0d8_new_target_revision BIGINT;
 DECLARE @gf33ff0d8_old_checkpoint_revision BIGINT;
 DECLARE @gf33ff0d8_old_coverage_state nvarchar(32);
 DECLARE @gf33ff0d8_old_indexed_through_revision BIGINT;
 DECLARE @gf33ff0d8_old_inflight_operation_id nvarchar(max);
 DECLARE @gf33ff0d8_old_job_id nvarchar(36);
 DECLARE @gf33ff0d8_old_lifecycle_state nvarchar(32);
 DECLARE @gf33ff0d8_old_readiness_state nvarchar(32);
 DECLARE @gf33ff0d8_old_settled_operation_id nvarchar(max);
 DECLARE @gf33ff0d8_old_target_corpus_revision BIGINT;
 DECLARE @gf33ff0d8_old_target_revision BIGINT;
 DECLARE @gf33ff0d8_valid BIGINT;
 DECLARE gf33ff0d8_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[checkpoint_revision],i.[coverage_state],i.[indexed_through_revision],i.[inflight_operation_id],i.[invalidated_at],i.[lifecycle_state],i.[promoted_at],i.[promotion_checkpoint_digest],i.[readiness_state],i.[settled_operation_id],i.[target_corpus_revision],i.[target_revision],d.[checkpoint_revision],d.[coverage_state],d.[indexed_through_revision],d.[inflight_operation_id],d.[job_id],d.[lifecycle_state],d.[readiness_state],d.[settled_operation_id],d.[target_corpus_revision],d.[target_revision] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id]);
 OPEN gf33ff0d8_rows;
 FETCH NEXT FROM gf33ff0d8_rows INTO @gf33ff0d8_new_checkpoint_revision,@gf33ff0d8_new_coverage_state,@gf33ff0d8_new_indexed_through_revision,@gf33ff0d8_new_inflight_operation_id,@gf33ff0d8_new_invalidated_at,@gf33ff0d8_new_lifecycle_state,@gf33ff0d8_new_promoted_at,@gf33ff0d8_new_promotion_checkpoint_digest,@gf33ff0d8_new_readiness_state,@gf33ff0d8_new_settled_operation_id,@gf33ff0d8_new_target_corpus_revision,@gf33ff0d8_new_target_revision,@gf33ff0d8_old_checkpoint_revision,@gf33ff0d8_old_coverage_state,@gf33ff0d8_old_indexed_through_revision,@gf33ff0d8_old_inflight_operation_id,@gf33ff0d8_old_job_id,@gf33ff0d8_old_lifecycle_state,@gf33ff0d8_old_readiness_state,@gf33ff0d8_old_settled_operation_id,@gf33ff0d8_old_target_corpus_revision,@gf33ff0d8_old_target_revision;
 WHILE @@FETCH_STATUS=0 BEGIN


    
IF NOT ((CONVERT(varbinary(max),@gf33ff0d8_new_target_revision)=CONVERT(varbinary(max),@gf33ff0d8_old_target_revision) OR (@gf33ff0d8_new_target_revision IS NULL AND @gf33ff0d8_old_target_revision IS NULL))) OR NOT ((CONVERT(varbinary(max),@gf33ff0d8_new_target_corpus_revision)=CONVERT(varbinary(max),@gf33ff0d8_old_target_corpus_revision) OR (@gf33ff0d8_new_target_corpus_revision IS NULL AND @gf33ff0d8_old_target_corpus_revision IS NULL))) OR NOT ((CONVERT(varbinary(max),@gf33ff0d8_new_coverage_state)=CONVERT(varbinary(max),@gf33ff0d8_old_coverage_state) OR (@gf33ff0d8_new_coverage_state IS NULL AND @gf33ff0d8_old_coverage_state IS NULL))) OR NOT ((CONVERT(varbinary(max),@gf33ff0d8_new_readiness_state)=CONVERT(varbinary(max),@gf33ff0d8_old_readiness_state) OR (@gf33ff0d8_new_readiness_state IS NULL AND @gf33ff0d8_old_readiness_state IS NULL))) BEGIN
SELECT @gf33ff0d8_valid=COUNT(*) WHERE
        NOT ((NOT ((@gf33ff0d8_new_target_revision IS NOT NULL AND @gf33ff0d8_old_target_revision IS NOT NULL AND
        @gf33ff0d8_new_target_revision=@gf33ff0d8_old_target_revision) OR (@gf33ff0d8_new_target_revision IS NULL AND @gf33ff0d8_old_target_revision IS
        NULL)) AND NOT ( @gf33ff0d8_old_lifecycle_state = 'active' AND @gf33ff0d8_new_lifecycle_state = @gf33ff0d8_old_lifecycle_state AND
        @gf33ff0d8_new_target_revision = @gf33ff0d8_old_target_revision + 1 AND @gf33ff0d8_new_target_corpus_revision >
        @gf33ff0d8_old_target_corpus_revision AND @gf33ff0d8_new_checkpoint_revision = @gf33ff0d8_old_checkpoint_revision AND
        @gf33ff0d8_new_indexed_through_revision = @gf33ff0d8_old_indexed_through_revision AND ((@gf33ff0d8_new_settled_operation_id IS NOT NULL
        AND @gf33ff0d8_old_settled_operation_id IS NOT NULL AND
        (CASE WHEN CONVERT(varbinary(max),@gf33ff0d8_new_settled_operation_id)=CONVERT(varbinary(max),@gf33ff0d8_old_settled_operation_id) THEN 0 WHEN @gf33ff0d8_new_settled_operation_id IS NULL OR @gf33ff0d8_old_settled_operation_id IS NULL THEN NULL ELSE 1 END)=0) OR (@gf33ff0d8_new_settled_operation_id IS
        NULL AND @gf33ff0d8_old_settled_operation_id IS NULL)) AND ((@gf33ff0d8_new_inflight_operation_id IS NOT NULL AND
        @gf33ff0d8_old_inflight_operation_id IS NOT NULL AND
        (CASE WHEN CONVERT(varbinary(max),@gf33ff0d8_new_inflight_operation_id)=CONVERT(varbinary(max),@gf33ff0d8_old_inflight_operation_id) THEN 0 WHEN @gf33ff0d8_new_inflight_operation_id IS NULL OR @gf33ff0d8_old_inflight_operation_id IS NULL THEN NULL ELSE 1 END)=0) OR (@gf33ff0d8_new_inflight_operation_id
        IS NULL AND @gf33ff0d8_old_inflight_operation_id IS NULL)) AND @gf33ff0d8_new_promotion_checkpoint_digest IS NULL AND
        @gf33ff0d8_new_promoted_at IS NULL AND @gf33ff0d8_new_invalidated_at IS NULL AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id =
        @gf33ff0d8_old_job_id AND (CASE WHEN CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbinary(max),N'relevance.projection.host_local.v1') THEN 0 WHEN jobs.job_type IS NULL OR 'relevance.projection.host_local.v1' IS NULL THEN NULL ELSE 1 END)=0 AND jobs.state IN
        ( 'queued' , 'running' ) ) )));
    IF @gf33ff0d8_valid<>1 BEGIN THROW 50030,'invalid host relevance projection target transition',1; END;
END;
 gf33ff0d8_continue:
 FETCH NEXT FROM gf33ff0d8_rows INTO @gf33ff0d8_new_checkpoint_revision,@gf33ff0d8_new_coverage_state,@gf33ff0d8_new_indexed_through_revision,@gf33ff0d8_new_inflight_operation_id,@gf33ff0d8_new_invalidated_at,@gf33ff0d8_new_lifecycle_state,@gf33ff0d8_new_promoted_at,@gf33ff0d8_new_promotion_checkpoint_digest,@gf33ff0d8_new_readiness_state,@gf33ff0d8_new_settled_operation_id,@gf33ff0d8_new_target_corpus_revision,@gf33ff0d8_new_target_revision,@gf33ff0d8_old_checkpoint_revision,@gf33ff0d8_old_coverage_state,@gf33ff0d8_old_indexed_through_revision,@gf33ff0d8_old_inflight_operation_id,@gf33ff0d8_old_job_id,@gf33ff0d8_old_lifecycle_state,@gf33ff0d8_old_readiness_state,@gf33ff0d8_old_settled_operation_id,@gf33ff0d8_old_target_corpus_revision,@gf33ff0d8_old_target_revision;
 END;
 CLOSE gf33ff0d8_rows;
 DEALLOCATE gf33ff0d8_rows;
-- relevance_projection_shape_upd
 SET NOCOUNT ON;
    IF (SELECT COUNT(*) FROM inserted)<>(SELECT COUNT(*) FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id])) THROW 50018,'Core projection identity is immutable',1;
DECLARE @g213bc747_new_acquisition_generation BIGINT;
 DECLARE @g213bc747_new_authorization_digest nvarchar(71);
 DECLARE @g213bc747_new_authorization_json nvarchar(max);
 DECLARE @g213bc747_new_checkpoint_revision BIGINT;
 DECLARE @g213bc747_new_coverage_state nvarchar(32);
 DECLARE @g213bc747_new_created_at nvarchar(max);
 DECLARE @g213bc747_new_embedding_binding_digest nvarchar(71);
 DECLARE @g213bc747_new_embedding_target_digest nvarchar(71);
 DECLARE @g213bc747_new_indexed_through_revision BIGINT;
 DECLARE @g213bc747_new_inflight_base_generation_digest nvarchar(71);
 DECLARE @g213bc747_new_inflight_batch_digest nvarchar(71);
 DECLARE @g213bc747_new_inflight_from_revision BIGINT;
 DECLARE @g213bc747_new_inflight_opened_at nvarchar(max);
 DECLARE @g213bc747_new_inflight_opening_acquisition_generation BIGINT;
 DECLARE @g213bc747_new_inflight_opening_checkpoint_revision BIGINT;
 DECLARE @g213bc747_new_inflight_opening_target_revision BIGINT;
 DECLARE @g213bc747_new_inflight_operation_id nvarchar(max);
 DECLARE @g213bc747_new_inflight_operation_kind nvarchar(32);
 DECLARE @g213bc747_new_inflight_target_corpus_revision BIGINT;
 DECLARE @g213bc747_new_inflight_target_generation_digest nvarchar(71);
 DECLARE @g213bc747_new_inflight_through_revision BIGINT;
 DECLARE @g213bc747_new_invalidated_at nvarchar(max);
 DECLARE @g213bc747_new_job_id nvarchar(36);
 DECLARE @g213bc747_new_last_acquired_at nvarchar(max);
 DECLARE @g213bc747_new_lifecycle_state nvarchar(32);
 DECLARE @g213bc747_new_maintenance_route_digest nvarchar(71);
 DECLARE @g213bc747_new_operation_route_digest nvarchar(71);
 DECLARE @g213bc747_new_promoted_at nvarchar(max);
 DECLARE @g213bc747_new_promotion_checkpoint_digest nvarchar(71);
 DECLARE @g213bc747_new_promotion_corpus_revision BIGINT;
 DECLARE @g213bc747_new_promotion_ranking_descriptor_digest nvarchar(71);
 DECLARE @g213bc747_new_promotion_reserved_at nvarchar(max);
 DECLARE @g213bc747_new_provider_id nvarchar(max);
 DECLARE @g213bc747_new_provider_plugin_id nvarchar(max);
 DECLARE @g213bc747_new_provider_receipt_digest nvarchar(71);
 DECLARE @g213bc747_new_provider_runtime_artifact_digest nvarchar(71);
 DECLARE @g213bc747_new_readiness_state nvarchar(32);
 DECLARE @g213bc747_new_settled_batch_digest nvarchar(71);
 DECLARE @g213bc747_new_settled_operation_id nvarchar(max);
 DECLARE @g213bc747_new_settled_operation_kind nvarchar(32);
 DECLARE @g213bc747_new_source_authority_id nvarchar(max);
 DECLARE @g213bc747_new_source_corpus_id nvarchar(max);
 DECLARE @g213bc747_new_target_corpus_revision BIGINT;
 DECLARE @g213bc747_new_target_generation BIGINT;
 DECLARE @g213bc747_new_target_generation_digest nvarchar(71);
 DECLARE @g213bc747_new_target_revision BIGINT;
 DECLARE @g213bc747_new_terminal_provider_outcome nvarchar(32);
 DECLARE @g213bc747_new_terminal_provider_outcome_digest nvarchar(71);
 DECLARE @g213bc747_new_updated_at nvarchar(max);
 DECLARE @g213bc747_valid BIGINT;
 DECLARE g213bc747_rows CURSOR LOCAL FAST_FORWARD FOR SELECT i.[acquisition_generation],i.[authorization_digest],i.[authorization_json],i.[checkpoint_revision],i.[coverage_state],i.[created_at],i.[embedding_binding_digest],i.[embedding_target_digest],i.[indexed_through_revision],i.[inflight_base_generation_digest],i.[inflight_batch_digest],i.[inflight_from_revision],i.[inflight_opened_at],i.[inflight_opening_acquisition_generation],i.[inflight_opening_checkpoint_revision],i.[inflight_opening_target_revision],i.[inflight_operation_id],i.[inflight_operation_kind],i.[inflight_target_corpus_revision],i.[inflight_target_generation_digest],i.[inflight_through_revision],i.[invalidated_at],i.[job_id],i.[last_acquired_at],i.[lifecycle_state],i.[maintenance_route_digest],i.[operation_route_digest],i.[promoted_at],i.[promotion_checkpoint_digest],i.[promotion_corpus_revision],i.[promotion_ranking_descriptor_digest],i.[promotion_reserved_at],i.[provider_id],i.[provider_plugin_id],i.[provider_receipt_digest],i.[provider_runtime_artifact_digest],i.[readiness_state],i.[settled_batch_digest],i.[settled_operation_id],i.[settled_operation_kind],i.[source_authority_id],i.[source_corpus_id],i.[target_corpus_revision],i.[target_generation],i.[target_generation_digest],i.[target_revision],i.[terminal_provider_outcome],i.[terminal_provider_outcome_digest],i.[updated_at] FROM inserted i JOIN deleted d ON CONVERT(varbinary(max),i.[job_id])=CONVERT(varbinary(max),d.[job_id]);
 OPEN g213bc747_rows;
 FETCH NEXT FROM g213bc747_rows INTO @g213bc747_new_acquisition_generation,@g213bc747_new_authorization_digest,@g213bc747_new_authorization_json,@g213bc747_new_checkpoint_revision,@g213bc747_new_coverage_state,@g213bc747_new_created_at,@g213bc747_new_embedding_binding_digest,@g213bc747_new_embedding_target_digest,@g213bc747_new_indexed_through_revision,@g213bc747_new_inflight_base_generation_digest,@g213bc747_new_inflight_batch_digest,@g213bc747_new_inflight_from_revision,@g213bc747_new_inflight_opened_at,@g213bc747_new_inflight_opening_acquisition_generation,@g213bc747_new_inflight_opening_checkpoint_revision,@g213bc747_new_inflight_opening_target_revision,@g213bc747_new_inflight_operation_id,@g213bc747_new_inflight_operation_kind,@g213bc747_new_inflight_target_corpus_revision,@g213bc747_new_inflight_target_generation_digest,@g213bc747_new_inflight_through_revision,@g213bc747_new_invalidated_at,@g213bc747_new_job_id,@g213bc747_new_last_acquired_at,@g213bc747_new_lifecycle_state,@g213bc747_new_maintenance_route_digest,@g213bc747_new_operation_route_digest,@g213bc747_new_promoted_at,@g213bc747_new_promotion_checkpoint_digest,@g213bc747_new_promotion_corpus_revision,@g213bc747_new_promotion_ranking_descriptor_digest,@g213bc747_new_promotion_reserved_at,@g213bc747_new_provider_id,@g213bc747_new_provider_plugin_id,@g213bc747_new_provider_receipt_digest,@g213bc747_new_provider_runtime_artifact_digest,@g213bc747_new_readiness_state,@g213bc747_new_settled_batch_digest,@g213bc747_new_settled_operation_id,@g213bc747_new_settled_operation_kind,@g213bc747_new_source_authority_id,@g213bc747_new_source_corpus_id,@g213bc747_new_target_corpus_revision,@g213bc747_new_target_generation,@g213bc747_new_target_generation_digest,@g213bc747_new_target_revision,@g213bc747_new_terminal_provider_outcome,@g213bc747_new_terminal_provider_outcome_digest,@g213bc747_new_updated_at;
 WHILE @@FETCH_STATUS=0 BEGIN


    SELECT @g213bc747_valid=COUNT(*) WHERE
        ((LEN((TRIM(@g213bc747_new_job_id))+N'#')-1) > 0 AND @g213bc747_new_job_id = TRIM(@g213bc747_new_job_id)) AND ((ISJSON(@g213bc747_new_authorization_json,VALUE)=1) AND (CASE ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8) WHEN 'INTEGER' THEN 'number' WHEN 'float' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER(((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,NULL,NULL) WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)) END) = 'object' AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'schema_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'schema_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),N'relevance.projection.host_local.job_authorization.v1') THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'schema_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'schema_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR 'relevance.projection.host_local.job_authorization.v1' IS NULL THEN NULL ELSE 1 END)=0 AND (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'schema_version',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))) = 1 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'job_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'job_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@g213bc747_new_job_id) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'job_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'job_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @g213bc747_new_job_id IS NULL THEN NULL ELSE 1 END)=0
        AND (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'job_type') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'job_type',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),N'relevance.projection.host_local.v1') THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'job_type') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'job_type',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR 'relevance.projection.host_local.v1' IS NULL THEN NULL ELSE 1 END)=0) AND ((LEN((@g213bc747_new_authorization_digest)+N'#')-1) = 71 AND
        SUBSTRING(@g213bc747_new_authorization_digest, 1, 7) = 'sha256:' AND NOT REGEXP_LIKE(SUBSTRING(@g213bc747_new_authorization_digest,
        8), '[^0-9a-f]' , 'c' )) AND ((LEN((@g213bc747_new_operation_route_digest)+N'#')-1) = 71 AND
        SUBSTRING(@g213bc747_new_operation_route_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(SUBSTRING(@g213bc747_new_operation_route_digest, 8), '[^0-9a-f]' , 'c' ) AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'operation_route_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'operation_route_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@g213bc747_new_operation_route_digest) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'operation_route_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'operation_route_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @g213bc747_new_operation_route_digest IS NULL THEN NULL ELSE 1 END)=0) AND ((LEN((@g213bc747_new_maintenance_route_digest)+N'#')-1) = 71 AND
        SUBSTRING(@g213bc747_new_maintenance_route_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(SUBSTRING(@g213bc747_new_maintenance_route_digest, 8), '[^0-9a-f]' , 'c' ) AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'maintenance_route_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'maintenance_route_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@g213bc747_new_maintenance_route_digest) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'maintenance_route_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'maintenance_route_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @g213bc747_new_maintenance_route_digest IS NULL THEN NULL ELSE 1 END)=0) AND ((LEN((TRIM(@g213bc747_new_source_authority_id))+N'#')-1) > 0 AND
        (CASE WHEN CONVERT(varbinary(max),@g213bc747_new_source_authority_id)=CONVERT(varbinary(max),TRIM(@g213bc747_new_source_authority_id)) THEN 0 WHEN @g213bc747_new_source_authority_id IS NULL OR TRIM(@g213bc747_new_source_authority_id) IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'source_authority_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'source_authority_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@g213bc747_new_source_authority_id) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'source_authority_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'source_authority_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @g213bc747_new_source_authority_id IS NULL THEN NULL ELSE 1 END)=0) AND ((LEN((TRIM(@g213bc747_new_source_corpus_id))+N'#')-1) > 0 AND
        (CASE WHEN CONVERT(varbinary(max),@g213bc747_new_source_corpus_id)=CONVERT(varbinary(max),TRIM(@g213bc747_new_source_corpus_id)) THEN 0 WHEN @g213bc747_new_source_corpus_id IS NULL OR TRIM(@g213bc747_new_source_corpus_id) IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'source_corpus_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'source_corpus_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@g213bc747_new_source_corpus_id) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'source_corpus_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'source_corpus_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @g213bc747_new_source_corpus_id IS NULL THEN NULL ELSE 1 END)=0) AND ((LEN((TRIM(@g213bc747_new_provider_id))+N'#')-1) > 0 AND
        (CASE WHEN CONVERT(varbinary(max),@g213bc747_new_provider_id)=CONVERT(varbinary(max),TRIM(@g213bc747_new_provider_id)) THEN 0 WHEN @g213bc747_new_provider_id IS NULL OR TRIM(@g213bc747_new_provider_id) IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'provider_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'provider_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@g213bc747_new_provider_id) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'provider_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'provider_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @g213bc747_new_provider_id IS NULL THEN NULL ELSE 1 END)=0) AND ((LEN((TRIM(@g213bc747_new_provider_plugin_id))+N'#')-1) > 0 AND
        (CASE WHEN CONVERT(varbinary(max),@g213bc747_new_provider_plugin_id)=CONVERT(varbinary(max),TRIM(@g213bc747_new_provider_plugin_id)) THEN 0 WHEN @g213bc747_new_provider_plugin_id IS NULL OR TRIM(@g213bc747_new_provider_plugin_id) IS NULL THEN NULL ELSE 1 END)=0 AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'provider_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'provider_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@g213bc747_new_provider_plugin_id) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'provider_plugin_id') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'provider_plugin_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @g213bc747_new_provider_plugin_id IS NULL THEN NULL ELSE 1 END)=0) AND ((LEN((@g213bc747_new_provider_runtime_artifact_digest)+N'#')-1) = 71 AND
        SUBSTRING(@g213bc747_new_provider_runtime_artifact_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(SUBSTRING(@g213bc747_new_provider_runtime_artifact_digest, 8), '[^0-9a-f]' , 'c' ) AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'provider_runtime_artifact_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'provider_runtime_artifact_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@g213bc747_new_provider_runtime_artifact_digest) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'provider_runtime_artifact_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'provider_runtime_artifact_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @g213bc747_new_provider_runtime_artifact_digest IS NULL THEN NULL ELSE 1 END)=0) AND ((LEN((@g213bc747_new_embedding_target_digest)+N'#')-1) = 71
        AND SUBSTRING(@g213bc747_new_embedding_target_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(SUBSTRING(@g213bc747_new_embedding_target_digest, 8), '[^0-9a-f]' , 'c' ) AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'embedding_target_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'embedding_target_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@g213bc747_new_embedding_target_digest) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'embedding_target_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'embedding_target_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @g213bc747_new_embedding_target_digest IS NULL THEN NULL ELSE 1 END)=0) AND ((LEN((@g213bc747_new_embedding_binding_digest)+N'#')-1) = 71 AND
        SUBSTRING(@g213bc747_new_embedding_binding_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(SUBSTRING(@g213bc747_new_embedding_binding_digest, 8), '[^0-9a-f]' , 'c' ) AND
        (CASE WHEN CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'embedding_binding_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'embedding_binding_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END))=CONVERT(varbinary(max),@g213bc747_new_embedding_binding_digest) THEN 0 WHEN (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'embedding_binding_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'embedding_binding_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL OR @g213bc747_new_embedding_binding_digest IS NULL THEN NULL ELSE 1 END)=0) AND (@g213bc747_new_target_generation > 0 AND @g213bc747_new_target_generation <=
        9007199254740991 AND (TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$.target_generation',N'generation',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))) = @g213bc747_new_target_generation) AND ((LEN((@g213bc747_new_target_generation_digest)+N'#')-1) = 71 AND
        SUBSTRING(@g213bc747_new_target_generation_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(SUBSTRING(@g213bc747_new_target_generation_digest, 8), '[^0-9a-f]' , 'c' )) AND (@g213bc747_new_lifecycle_state IN (
        'active' , 'promotion_reserved' , 'promoted' , 'invalidated' , 'outcome_unknown' )) AND
        (@g213bc747_new_readiness_state IN ( 'indexing' , 'degraded' , 'ready' , 'unavailable' )) AND
        (@g213bc747_new_acquisition_generation >= 0 AND @g213bc747_new_acquisition_generation <= 9007199254740991) AND
        (@g213bc747_new_checkpoint_revision >= 0 AND @g213bc747_new_checkpoint_revision <= 9007199254740991) AND (@g213bc747_new_target_revision
        >= 0 AND @g213bc747_new_target_revision <= 9007199254740991) AND (@g213bc747_new_target_corpus_revision >= 0 AND
        @g213bc747_new_target_corpus_revision <= 9007199254740991) AND (@g213bc747_new_indexed_through_revision >= 0 AND
        @g213bc747_new_indexed_through_revision <= @g213bc747_new_target_corpus_revision) AND (@g213bc747_new_coverage_state IN ( 'lagging' ,
        'partial' , 'complete' ) AND ( (@g213bc747_new_coverage_state = 'complete' AND @g213bc747_new_indexed_through_revision =
        @g213bc747_new_target_corpus_revision) OR (@g213bc747_new_coverage_state = 'lagging' AND @g213bc747_new_indexed_through_revision <
        @g213bc747_new_target_corpus_revision) OR @g213bc747_new_coverage_state = 'partial' )) AND (@g213bc747_new_settled_operation_kind IS NULL
        OR @g213bc747_new_settled_operation_kind IN ( 'seed' , 'apply' , 'finalize' )) AND (@g213bc747_new_settled_batch_digest IS NULL
        OR ( (LEN((@g213bc747_new_settled_batch_digest)+N'#')-1) = 71 AND SUBSTRING(@g213bc747_new_settled_batch_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(SUBSTRING(@g213bc747_new_settled_batch_digest, 8), '[^0-9a-f]' , 'c' ) )) AND (@g213bc747_new_provider_receipt_digest
        IS NULL OR ( (LEN((@g213bc747_new_provider_receipt_digest)+N'#')-1) = 71 AND SUBSTRING(@g213bc747_new_provider_receipt_digest, 1, 7) =
        'sha256:' AND NOT REGEXP_LIKE(SUBSTRING(@g213bc747_new_provider_receipt_digest, 8), '[^0-9a-f]' , 'c' ) )) AND
        (@g213bc747_new_terminal_provider_outcome IS NULL OR @g213bc747_new_terminal_provider_outcome IN ( 'not_committed' ,
        'outcome_unknown' )) AND (@g213bc747_new_terminal_provider_outcome_digest IS NULL OR (
        (LEN((@g213bc747_new_terminal_provider_outcome_digest)+N'#')-1) = 71 AND SUBSTRING(@g213bc747_new_terminal_provider_outcome_digest, 1, 7)
        = 'sha256:' AND NOT REGEXP_LIKE(SUBSTRING(@g213bc747_new_terminal_provider_outcome_digest, 8), '[^0-9a-f]' , 'c' ) ))
        AND (@g213bc747_new_inflight_operation_kind IS NULL OR @g213bc747_new_inflight_operation_kind IN ( 'seed' , 'apply' ,
        'finalize' )) AND ((LEN((TRIM(@g213bc747_new_created_at))+N'#')-1) > 0 AND
        (CASE WHEN CONVERT(varbinary(max),@g213bc747_new_created_at)=CONVERT(varbinary(max),TRIM(@g213bc747_new_created_at)) THEN 0 WHEN @g213bc747_new_created_at IS NULL OR TRIM(@g213bc747_new_created_at) IS NULL THEN NULL ELSE 1 END)=0) AND ((LEN((TRIM(@g213bc747_new_updated_at))+N'#')-1) > 0 AND
        (CASE WHEN CONVERT(varbinary(max),@g213bc747_new_updated_at)=CONVERT(varbinary(max),TRIM(@g213bc747_new_updated_at)) THEN 0 WHEN @g213bc747_new_updated_at IS NULL OR TRIM(@g213bc747_new_updated_at) IS NULL THEN NULL ELSE 1 END)=0) AND (@g213bc747_new_last_acquired_at IS NULL OR
        ((LEN((TRIM(@g213bc747_new_last_acquired_at))+N'#')-1) > 0 AND
        (CASE WHEN CONVERT(varbinary(max),@g213bc747_new_last_acquired_at)=CONVERT(varbinary(max),TRIM(@g213bc747_new_last_acquired_at)) THEN 0 WHEN @g213bc747_new_last_acquired_at IS NULL OR TRIM(@g213bc747_new_last_acquired_at) IS NULL THEN NULL ELSE 1 END)=0)) AND (@g213bc747_new_promotion_reserved_at IS
        NULL OR ( (LEN((TRIM(@g213bc747_new_promotion_reserved_at))+N'#')-1) > 0 AND
        (CASE WHEN CONVERT(varbinary(max),@g213bc747_new_promotion_reserved_at)=CONVERT(varbinary(max),TRIM(@g213bc747_new_promotion_reserved_at)) THEN 0 WHEN @g213bc747_new_promotion_reserved_at IS NULL OR TRIM(@g213bc747_new_promotion_reserved_at) IS NULL THEN NULL ELSE 1 END)=0 )) AND (@g213bc747_new_promoted_at IS
        NULL OR ((LEN((TRIM(@g213bc747_new_promoted_at))+N'#')-1) > 0 AND
        (CASE WHEN CONVERT(varbinary(max),@g213bc747_new_promoted_at)=CONVERT(varbinary(max),TRIM(@g213bc747_new_promoted_at)) THEN 0 WHEN @g213bc747_new_promoted_at IS NULL OR TRIM(@g213bc747_new_promoted_at) IS NULL THEN NULL ELSE 1 END)=0)) AND (@g213bc747_new_invalidated_at IS NULL OR
        ((LEN((TRIM(@g213bc747_new_invalidated_at))+N'#')-1) > 0 AND
        (CASE WHEN CONVERT(varbinary(max),@g213bc747_new_invalidated_at)=CONVERT(varbinary(max),TRIM(@g213bc747_new_invalidated_at)) THEN 0 WHEN @g213bc747_new_invalidated_at IS NULL OR TRIM(@g213bc747_new_invalidated_at) IS NULL THEN NULL ELSE 1 END)=0)) AND (((@g213bc747_new_acquisition_generation=0
        AND @g213bc747_new_last_acquired_at IS NULL) OR (@g213bc747_new_acquisition_generation>0 AND @g213bc747_new_last_acquired_at IS NOT
        NULL))) AND (( @g213bc747_new_terminal_provider_outcome IS NULL AND @g213bc747_new_terminal_provider_outcome_digest IS NULL )
        OR ( @g213bc747_new_inflight_operation_id IS NOT NULL AND @g213bc747_new_terminal_provider_outcome_digest IS NOT NULL AND ( (
        @g213bc747_new_lifecycle_state = 'invalidated' AND @g213bc747_new_terminal_provider_outcome = 'not_committed' ) OR (
        @g213bc747_new_lifecycle_state = 'outcome_unknown' AND @g213bc747_new_terminal_provider_outcome = 'outcome_unknown' ) ) )) AND
        (( @g213bc747_new_settled_operation_id IS NULL AND @g213bc747_new_settled_operation_kind IS NULL AND @g213bc747_new_settled_batch_digest
        IS NULL AND @g213bc747_new_provider_receipt_digest IS NULL ) OR ( @g213bc747_new_settled_operation_id IS NOT NULL AND
        (LEN((TRIM(@g213bc747_new_settled_operation_id))+N'#')-1) > 0 AND @g213bc747_new_settled_operation_kind IS NOT NULL AND
        @g213bc747_new_provider_receipt_digest IS NOT NULL AND ( (@g213bc747_new_settled_operation_kind = 'apply' AND
        @g213bc747_new_settled_batch_digest IS NOT NULL) OR ( @g213bc747_new_settled_operation_kind IN ( 'seed' , 'finalize' ) AND
        @g213bc747_new_settled_batch_digest IS NULL ) ) )) AND (( @g213bc747_new_inflight_operation_id IS NULL AND
        @g213bc747_new_inflight_operation_kind IS NULL AND @g213bc747_new_inflight_opening_acquisition_generation IS NULL AND
        @g213bc747_new_inflight_opening_checkpoint_revision IS NULL AND @g213bc747_new_inflight_opening_target_revision IS NULL AND
        @g213bc747_new_inflight_target_generation_digest IS NULL AND @g213bc747_new_inflight_base_generation_digest IS NULL AND
        @g213bc747_new_inflight_target_corpus_revision IS NULL AND @g213bc747_new_inflight_from_revision IS NULL AND
        @g213bc747_new_inflight_through_revision IS NULL AND @g213bc747_new_inflight_batch_digest IS NULL AND @g213bc747_new_inflight_opened_at
        IS NULL ) OR ( @g213bc747_new_inflight_operation_id IS NOT NULL AND (LEN((TRIM(@g213bc747_new_inflight_operation_id))+N'#')-1) > 0 AND
        @g213bc747_new_inflight_operation_kind IS NOT NULL AND @g213bc747_new_inflight_opening_acquisition_generation > 0 AND
        @g213bc747_new_inflight_opening_acquisition_generation <= @g213bc747_new_acquisition_generation AND
        @g213bc747_new_inflight_opening_checkpoint_revision = @g213bc747_new_checkpoint_revision AND
        @g213bc747_new_inflight_opening_target_revision <= @g213bc747_new_target_revision AND @g213bc747_new_inflight_target_generation_digest =
        @g213bc747_new_target_generation_digest AND ((@g213bc747_new_inflight_base_generation_digest IS NOT NULL AND
        (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'base_generation_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NOT NULL AND
        (CASE WHEN CONVERT(varbinary(max),@g213bc747_new_inflight_base_generation_digest)=CONVERT(varbinary(max),(CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'base_generation_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END)) THEN 0 WHEN @g213bc747_new_inflight_base_generation_digest IS NULL OR (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'base_generation_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS NULL THEN NULL ELSE 1 END)=0) OR (@g213bc747_new_inflight_base_generation_digest IS
        NULL AND (CASE WHEN ((CASE [__core__].core_json_type(@g213bc747_new_authorization_json,N'$',N'base_generation_digest') WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN 'DECIMAL' WHEN 3 THEN 'BOOLEAN' WHEN 4 THEN 'ARRAY' WHEN 5 THEN 'OBJECT' END) COLLATE Latin1_General_100_BIN2_UTF8)='STRING' THEN (([__core__].core_json_scalar(@g213bc747_new_authorization_json,N'$',N'base_generation_digest',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) COLLATE Latin1_General_100_BIN2_UTF8) END) IS
        NULL)) AND @g213bc747_new_inflight_target_corpus_revision >= 0 AND @g213bc747_new_inflight_target_corpus_revision <=
        @g213bc747_new_target_corpus_revision AND @g213bc747_new_inflight_from_revision >= 0 AND @g213bc747_new_inflight_through_revision >=
        @g213bc747_new_inflight_from_revision AND @g213bc747_new_inflight_opened_at IS NOT NULL AND
        (LEN((TRIM(@g213bc747_new_inflight_opened_at))+N'#')-1) > 0 AND ( ( @g213bc747_new_inflight_operation_kind = 'seed' AND
        @g213bc747_new_inflight_from_revision = 0 AND @g213bc747_new_inflight_batch_digest IS NULL ) OR ( @g213bc747_new_inflight_operation_kind
        = 'apply' AND @g213bc747_new_inflight_from_revision > 0 AND @g213bc747_new_inflight_through_revision <=
        @g213bc747_new_inflight_target_corpus_revision AND @g213bc747_new_inflight_batch_digest IS NOT NULL ) OR (
        @g213bc747_new_inflight_operation_kind = 'finalize' AND @g213bc747_new_inflight_from_revision =
        @g213bc747_new_inflight_target_corpus_revision AND @g213bc747_new_inflight_through_revision =
        @g213bc747_new_inflight_target_corpus_revision AND @g213bc747_new_inflight_batch_digest IS NULL ) ) )) AND
        (((@g213bc747_new_promotion_checkpoint_digest IS NULL AND @g213bc747_new_promotion_ranking_descriptor_digest IS NULL) OR
        (@g213bc747_new_promotion_checkpoint_digest IS NOT NULL AND @g213bc747_new_promotion_ranking_descriptor_digest IS NOT NULL))
        AND ((@g213bc747_new_promotion_checkpoint_digest IS NULL AND @g213bc747_new_promotion_corpus_revision IS NULL) OR
        (@g213bc747_new_promotion_checkpoint_digest IS NOT NULL AND @g213bc747_new_promotion_corpus_revision IS NOT NULL)) AND
        ((@g213bc747_new_promotion_checkpoint_digest IS NULL AND @g213bc747_new_promotion_reserved_at IS NULL) OR
        (@g213bc747_new_promotion_checkpoint_digest IS NOT NULL AND @g213bc747_new_promotion_reserved_at IS NOT NULL))) AND ((
        @g213bc747_new_lifecycle_state = 'active' AND ( (@g213bc747_new_readiness_state = 'indexing' AND @g213bc747_new_coverage_state IN (
        'lagging' , 'complete' )) OR (@g213bc747_new_readiness_state = 'degraded' AND @g213bc747_new_coverage_state = 'partial' ) ) AND
        @g213bc747_new_promotion_checkpoint_digest IS NULL AND @g213bc747_new_promoted_at IS NULL AND @g213bc747_new_invalidated_at IS NULL ) OR
        ( @g213bc747_new_lifecycle_state = 'promotion_reserved' AND @g213bc747_new_readiness_state = 'indexing' AND
        @g213bc747_new_promotion_checkpoint_digest IS NOT NULL AND @g213bc747_new_promoted_at IS NULL AND @g213bc747_new_invalidated_at IS NULL
        AND @g213bc747_new_inflight_operation_id IS NULL AND @g213bc747_new_settled_operation_kind = 'finalize' AND @g213bc747_new_coverage_state
        = 'complete' AND @g213bc747_new_promotion_corpus_revision = @g213bc747_new_target_corpus_revision ) OR ( @g213bc747_new_lifecycle_state =
        'promoted' AND @g213bc747_new_readiness_state = 'ready' AND @g213bc747_new_promotion_checkpoint_digest IS NOT NULL AND
        @g213bc747_new_promoted_at IS NOT NULL AND @g213bc747_new_invalidated_at IS NULL AND @g213bc747_new_inflight_operation_id IS NULL AND
        @g213bc747_new_settled_operation_kind = 'finalize' AND @g213bc747_new_coverage_state = 'complete' AND
        @g213bc747_new_promotion_corpus_revision = @g213bc747_new_target_corpus_revision ) OR ( @g213bc747_new_lifecycle_state = 'invalidated'
        AND @g213bc747_new_readiness_state = 'unavailable' AND @g213bc747_new_invalidated_at IS NOT NULL ) OR ( @g213bc747_new_lifecycle_state =
        'outcome_unknown' AND @g213bc747_new_readiness_state = 'unavailable' AND @g213bc747_new_invalidated_at IS NULL AND
        @g213bc747_new_promoted_at IS NULL AND @g213bc747_new_promotion_checkpoint_digest IS NULL AND @g213bc747_new_inflight_operation_id IS NOT
        NULL AND @g213bc747_new_terminal_provider_outcome = 'outcome_unknown' AND @g213bc747_new_terminal_provider_outcome_digest IS
        NOT NULL ));
    IF @g213bc747_valid<>1 BEGIN THROW 50030,'Invalid relevance projection shape',1; END;
 g213bc747_continue:
 FETCH NEXT FROM g213bc747_rows INTO @g213bc747_new_acquisition_generation,@g213bc747_new_authorization_digest,@g213bc747_new_authorization_json,@g213bc747_new_checkpoint_revision,@g213bc747_new_coverage_state,@g213bc747_new_created_at,@g213bc747_new_embedding_binding_digest,@g213bc747_new_embedding_target_digest,@g213bc747_new_indexed_through_revision,@g213bc747_new_inflight_base_generation_digest,@g213bc747_new_inflight_batch_digest,@g213bc747_new_inflight_from_revision,@g213bc747_new_inflight_opened_at,@g213bc747_new_inflight_opening_acquisition_generation,@g213bc747_new_inflight_opening_checkpoint_revision,@g213bc747_new_inflight_opening_target_revision,@g213bc747_new_inflight_operation_id,@g213bc747_new_inflight_operation_kind,@g213bc747_new_inflight_target_corpus_revision,@g213bc747_new_inflight_target_generation_digest,@g213bc747_new_inflight_through_revision,@g213bc747_new_invalidated_at,@g213bc747_new_job_id,@g213bc747_new_last_acquired_at,@g213bc747_new_lifecycle_state,@g213bc747_new_maintenance_route_digest,@g213bc747_new_operation_route_digest,@g213bc747_new_promoted_at,@g213bc747_new_promotion_checkpoint_digest,@g213bc747_new_promotion_corpus_revision,@g213bc747_new_promotion_ranking_descriptor_digest,@g213bc747_new_promotion_reserved_at,@g213bc747_new_provider_id,@g213bc747_new_provider_plugin_id,@g213bc747_new_provider_receipt_digest,@g213bc747_new_provider_runtime_artifact_digest,@g213bc747_new_readiness_state,@g213bc747_new_settled_batch_digest,@g213bc747_new_settled_operation_id,@g213bc747_new_settled_operation_kind,@g213bc747_new_source_authority_id,@g213bc747_new_source_corpus_id,@g213bc747_new_target_corpus_revision,@g213bc747_new_target_generation,@g213bc747_new_target_generation_digest,@g213bc747_new_target_revision,@g213bc747_new_terminal_provider_outcome,@g213bc747_new_terminal_provider_outcome_digest,@g213bc747_new_updated_at;
 END;
 CLOSE g213bc747_rows;
 DEALLOCATE g213bc747_rows;
UPDATE target SET [authorization_json]=i.[authorization_json],[authorization_digest]=i.[authorization_digest],[operation_route_digest]=i.[operation_route_digest],[maintenance_route_digest]=i.[maintenance_route_digest],[source_authority_id]=i.[source_authority_id],[source_corpus_id]=i.[source_corpus_id],[provider_id]=i.[provider_id],[provider_plugin_id]=i.[provider_plugin_id],[provider_runtime_artifact_digest]=i.[provider_runtime_artifact_digest],[embedding_target_digest]=i.[embedding_target_digest],[embedding_binding_digest]=i.[embedding_binding_digest],[target_generation]=i.[target_generation],[target_generation_digest]=i.[target_generation_digest],[lifecycle_state]=i.[lifecycle_state],[readiness_state]=i.[readiness_state],[acquisition_generation]=i.[acquisition_generation],[checkpoint_revision]=i.[checkpoint_revision],[target_revision]=i.[target_revision],[target_corpus_revision]=i.[target_corpus_revision],[indexed_through_revision]=i.[indexed_through_revision],[coverage_state]=i.[coverage_state],[settled_operation_id]=i.[settled_operation_id],[settled_operation_kind]=i.[settled_operation_kind],[settled_batch_digest]=i.[settled_batch_digest],[provider_receipt_digest]=i.[provider_receipt_digest],[terminal_provider_outcome]=i.[terminal_provider_outcome],[terminal_provider_outcome_digest]=i.[terminal_provider_outcome_digest],[inflight_operation_id]=i.[inflight_operation_id],[inflight_operation_kind]=i.[inflight_operation_kind],[inflight_opening_acquisition_generation]=i.[inflight_opening_acquisition_generation],[inflight_opening_checkpoint_revision]=i.[inflight_opening_checkpoint_revision],[inflight_opening_target_revision]=i.[inflight_opening_target_revision],[inflight_target_generation_digest]=i.[inflight_target_generation_digest],[inflight_base_generation_digest]=i.[inflight_base_generation_digest],[inflight_target_corpus_revision]=i.[inflight_target_corpus_revision],[inflight_from_revision]=i.[inflight_from_revision],[inflight_through_revision]=i.[inflight_through_revision],[inflight_batch_digest]=i.[inflight_batch_digest],[inflight_opened_at]=i.[inflight_opened_at],[promotion_checkpoint_digest]=i.[promotion_checkpoint_digest],[promotion_ranking_descriptor_digest]=i.[promotion_ranking_descriptor_digest],[promotion_corpus_revision]=i.[promotion_corpus_revision],[created_at]=i.[created_at],[updated_at]=i.[updated_at],[last_acquired_at]=i.[last_acquired_at],[promotion_reserved_at]=i.[promotion_reserved_at],[promoted_at]=i.[promoted_at],[invalidated_at]=i.[invalidated_at] FROM relevance_host_projection_coordination target JOIN inserted i ON CONVERT(varbinary(max),target.[job_id])=CONVERT(varbinary(max),i.[job_id]);
END
/
