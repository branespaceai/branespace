-- Explicit scalar TEXT casts keep this definition stable through pg_dump/restore.
-- PostgreSQL rewrites the original VARCHAR-array cast on restore; its equivalent
-- deparse then differs from the exact catalog fingerprint. Accepted values stay
-- unchanged, and the replacement is atomic within the migration transaction.
ALTER TABLE routing_profiles
    DROP CONSTRAINT routing_profiles_context_strategy_check,
    ADD CONSTRAINT routing_profiles_context_strategy_check
        CHECK (context_strategy::TEXT IN ('compact'::TEXT, 'recent'::TEXT));
