-- Completed base compatibility is proved by the current application owner.
-- Keep historical coordinates immutable and recheck exact durable lineage.
-- Runtime, source recipe and current grant proofs remain owner prerequisites.
DROP TRIGGER relevance_host_projection_insert_generation_guard;

CREATE TRIGGER relevance_host_projection_insert_generation_guard
BEFORE INSERT ON relevance_host_projection_coordination
WHEN EXISTS (
        SELECT 1
        FROM relevance_host_projection_coordination AS prior
        WHERE prior.source_authority_id = NEW.source_authority_id
            AND prior.source_corpus_id = NEW.source_corpus_id
            AND json_extract(prior.authorization_json, '$.source_plugin_id')
                = json_extract(NEW.authorization_json, '$.source_plugin_id')
            AND prior.provider_id = NEW.provider_id
            AND prior.provider_plugin_id = NEW.provider_plugin_id
            AND prior.target_generation >= NEW.target_generation
    )
    OR NOT (
        (
            json_type(NEW.authorization_json, '$.base_generation') = 'null'
            AND json_type(NEW.authorization_json, '$.base_generation_digest') = 'null'
            AND json_type(
                NEW.authorization_json,
                '$.target_generation.base_generation_digest'
            ) = 'null'
        )
        OR (
            json_type(NEW.authorization_json, '$.base_generation') = 'object'
            AND (
                SELECT COUNT(*)
                FROM json_each(NEW.authorization_json, '$.base_generation')
            ) = 11
            AND json_type(NEW.authorization_json, '$.base_generation_digest') = 'text'
            AND json_extract(
                NEW.authorization_json,
                '$.target_generation.base_generation_digest'
            ) = json_extract(NEW.authorization_json, '$.base_generation_digest')
            AND json_extract(
                NEW.authorization_json,
                '$.base_generation.projection_space_digest'
            ) = json_extract(
                NEW.authorization_json,
                '$.target_generation.projection_space_digest'
            )
            AND json_extract(NEW.authorization_json, '$.base_generation.generation')
                < NEW.target_generation
            AND json_extract(
                NEW.authorization_json,
                '$.base_generation.indexed_through_revision'
            ) <= NEW.target_corpus_revision
            AND EXISTS (
                SELECT 1
                FROM relevance_host_projection_coordination AS base
                WHERE base.job_id = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.job_id'
                    )
                    AND base.lifecycle_state = 'promoted'
                    AND base.readiness_state = 'ready'
                    AND base.coverage_state = 'complete'
                    AND base.inflight_operation_id IS NULL
                    AND base.source_authority_id = NEW.source_authority_id
                    AND base.source_corpus_id = NEW.source_corpus_id
                    AND json_extract(base.authorization_json, '$.source_plugin_id')
                        = json_extract(NEW.authorization_json, '$.source_plugin_id')
                    AND base.provider_id = NEW.provider_id
                    AND base.provider_plugin_id = NEW.provider_plugin_id
                    AND json_extract(base.authorization_json, '$.facet_set')
                        = json_extract(NEW.authorization_json, '$.facet_set')
                    AND base.maintenance_route_digest = json_extract(
                        NEW.authorization_json, '$.base_generation.maintenance_route_digest'
                    )
                    AND json_extract(
                        base.authorization_json, '$.target_generation.projection_space_digest'
                    ) = json_extract(
                        NEW.authorization_json, '$.base_generation.projection_space_digest'
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM relevance_host_projection_abandonments AS abandoned
                        WHERE abandoned.job_id = base.job_id
                    )
                    AND base.target_generation = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.generation'
                    )
                    AND base.target_generation_digest = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.target_generation_digest'
                    )
                    AND base.promotion_ranking_descriptor_digest = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.ranking_descriptor_digest'
                    )
                    AND base.promotion_checkpoint_digest = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.checkpoint_digest'
                    )
                    AND base.indexed_through_revision = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.indexed_through_revision'
                    )
                    AND base.provider_receipt_digest = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.provider_receipt_digest'
                    )
            )
        )
    )
BEGIN
    SELECT RAISE(ABORT, 'host relevance projection generation or base is invalid');
END;
