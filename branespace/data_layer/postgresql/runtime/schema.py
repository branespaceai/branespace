"""PostgreSQL managed lifecycle metadata, owned only by the operator role."""

import hashlib

SCHEMA = """
CREATE TABLE managed_namespace_history (
    revision BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    generation BIGINT NOT NULL CHECK (generation >= 0),
    phase TEXT NOT NULL CHECK (phase IN ('ready','draining','migrating','recovery')),
    schema_checksum TEXT NOT NULL
);
CREATE TABLE managed_migration_steps (
    revision BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    step_id TEXT NOT NULL,
    checksum TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('started','applied'))
);
CREATE TRIGGER managed_history_append_only BEFORE UPDATE OR DELETE OR TRUNCATE
    ON managed_namespace_history FOR EACH STATEMENT EXECUTE FUNCTION reject_core_event_mutation();
CREATE TRIGGER managed_steps_append_only BEFORE UPDATE OR DELETE OR TRUNCATE
    ON managed_migration_steps FOR EACH STATEMENT EXECUTE FUNCTION reject_core_event_mutation();
"""
SCHEMA_CHECKSUM = hashlib.sha256(SCHEMA.encode()).hexdigest()
