CREATE TABLE memory_revectorization_job_authorizations (
    job_id TEXT NOT NULL PRIMARY KEY CHECK (
        typeof(job_id) = 'text'
        AND length(trim(job_id)) > 0
        AND job_id = trim(job_id)
    ) REFERENCES jobs(id),
    authorization_json TEXT NOT NULL CHECK (
        typeof(authorization_json) = 'text'
        AND CASE
            WHEN json_valid(authorization_json)
            THEN COALESCE((
                json_type(authorization_json) = 'object'
                AND json_extract(authorization_json, '$.schema_id')
                    = 'memory.revectorize.job_authorization.v1'
                AND json_extract(authorization_json, '$.job_id') = job_id
                AND json_extract(authorization_json, '$.job_type') = 'memory.revectorize.v1'
                AND json_extract(authorization_json, '$.provider.provider_id') = provider_id
                AND json_extract(authorization_json, '$.provider.provider_plugin_id')
                    = provider_plugin_id
                AND json_extract(
                    authorization_json,
                    '$.provider.activated_manifest_digest'
                ) = provider_activated_manifest_digest
                AND json_extract(
                    authorization_json,
                    '$.provider.runtime_artifact_revision'
                ) = provider_runtime_artifact_revision
                AND json_extract(authorization_json, '$.memory_scope.memory_scope_id')
                    = memory_scope_id
                AND json_extract(authorization_json, '$.memory_scope.digest')
                    = memory_scope_digest
                AND json_extract(authorization_json, '$.authority_scope.schema_id')
                    = authority_scope_schema_id
                AND json_extract(authorization_json, '$.authority_scope.digest')
                    = authority_scope_digest
                AND json_extract(authorization_json, '$.binding.schema_id')
                    = binding_schema_id
                AND json_extract(authorization_json, '$.binding.digest') = binding_digest
            ), 0)
            ELSE 0
        END
    ),
    authorization_digest TEXT NOT NULL CHECK (
        typeof(authorization_digest) = 'text'
        AND length(authorization_digest) = 71
        AND substr(authorization_digest, 1, 7) = 'sha256:'
        AND substr(authorization_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    provider_id TEXT NOT NULL CHECK (
        typeof(provider_id) = 'text'
        AND length(trim(provider_id)) > 0
        AND provider_id = trim(provider_id)
    ),
    provider_plugin_id TEXT NOT NULL CHECK (
        typeof(provider_plugin_id) = 'text'
        AND length(trim(provider_plugin_id)) > 0
        AND provider_plugin_id = trim(provider_plugin_id)
    ),
    provider_activated_manifest_digest TEXT NOT NULL CHECK (
        typeof(provider_activated_manifest_digest) = 'text'
        AND length(provider_activated_manifest_digest) = 71
        AND substr(provider_activated_manifest_digest, 1, 7) = 'sha256:'
        AND substr(provider_activated_manifest_digest, 8)
            NOT GLOB '*[^0123456789abcdef]*'
    ),
    provider_runtime_artifact_revision TEXT NOT NULL CHECK (
        typeof(provider_runtime_artifact_revision) = 'text'
        AND length(provider_runtime_artifact_revision) = 71
        AND substr(provider_runtime_artifact_revision, 1, 7) = 'sha256:'
        AND substr(provider_runtime_artifact_revision, 8)
            NOT GLOB '*[^0123456789abcdef]*'
    ),
    memory_scope_id TEXT NOT NULL CHECK (
        typeof(memory_scope_id) = 'text'
        AND length(trim(memory_scope_id)) > 0
        AND memory_scope_id = trim(memory_scope_id)
    ),
    memory_scope_digest TEXT NOT NULL CHECK (
        typeof(memory_scope_digest) = 'text'
        AND length(memory_scope_digest) = 71
        AND substr(memory_scope_digest, 1, 7) = 'sha256:'
        AND substr(memory_scope_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    authority_scope_schema_id TEXT NOT NULL CHECK (
        authority_scope_schema_id = 'memory.revectorize.authority_scope.v1'
    ),
    authority_scope_digest TEXT NOT NULL CHECK (
        typeof(authority_scope_digest) = 'text'
        AND length(authority_scope_digest) = 71
        AND substr(authority_scope_digest, 1, 7) = 'sha256:'
        AND substr(authority_scope_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    binding_schema_id TEXT NOT NULL CHECK (
        binding_schema_id = 'memory.revectorize.binding.v1'
    ),
    binding_digest TEXT NOT NULL CHECK (
        typeof(binding_digest) = 'text'
        AND length(binding_digest) = 71
        AND substr(binding_digest, 1, 7) = 'sha256:'
        AND substr(binding_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    state TEXT NOT NULL CHECK (
        state IN ('active', 'cancel_requested', 'cutover_reserved', 'invalidated')
    ),
    acquisition_generation INTEGER NOT NULL DEFAULT 0 CHECK (
        typeof(acquisition_generation) = 'integer'
        AND acquisition_generation >= 0
    ),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND length(trim(created_at)) > 0
        AND created_at = trim(created_at)
    ),
    updated_at TEXT NOT NULL CHECK (
        typeof(updated_at) = 'text'
        AND length(trim(updated_at)) > 0
        AND updated_at = trim(updated_at)
    ),
    last_acquired_at TEXT CHECK (
        last_acquired_at IS NULL
        OR (
            typeof(last_acquired_at) = 'text'
            AND length(trim(last_acquired_at)) > 0
            AND last_acquired_at = trim(last_acquired_at)
        )
    ),
    cancel_requested_at TEXT CHECK (
        cancel_requested_at IS NULL
        OR (
            typeof(cancel_requested_at) = 'text'
            AND length(trim(cancel_requested_at)) > 0
            AND cancel_requested_at = trim(cancel_requested_at)
        )
    ),
    cutover_reserved_at TEXT CHECK (
        cutover_reserved_at IS NULL
        OR (
            typeof(cutover_reserved_at) = 'text'
            AND length(trim(cutover_reserved_at)) > 0
            AND cutover_reserved_at = trim(cutover_reserved_at)
        )
    ),
    invalidated_at TEXT CHECK (
        invalidated_at IS NULL
        OR (
            typeof(invalidated_at) = 'text'
            AND length(trim(invalidated_at)) > 0
            AND invalidated_at = trim(invalidated_at)
        )
    ),
    CHECK (
        (acquisition_generation = 0 AND last_acquired_at IS NULL)
        OR (acquisition_generation > 0 AND last_acquired_at IS NOT NULL)
    ),
    CHECK (
        (
            state = 'active'
            AND cancel_requested_at IS NULL
            AND cutover_reserved_at IS NULL
            AND invalidated_at IS NULL
        ) OR (
            state = 'cancel_requested'
            AND cancel_requested_at IS NOT NULL
            AND cutover_reserved_at IS NULL
            AND invalidated_at IS NULL
        ) OR (
            state = 'cutover_reserved'
            AND cancel_requested_at IS NULL
            AND cutover_reserved_at IS NOT NULL
            AND invalidated_at IS NULL
        ) OR (
            state = 'invalidated'
            AND invalidated_at IS NOT NULL
            AND NOT (
                cancel_requested_at IS NOT NULL
                AND cutover_reserved_at IS NOT NULL
            )
        )
    )
);

CREATE UNIQUE INDEX memory_revectorization_one_live_build_per_corpus_idx
ON memory_revectorization_job_authorizations (provider_plugin_id, memory_scope_id)
WHERE state != 'invalidated';

CREATE INDEX memory_revectorization_job_authorizations_state_idx
ON memory_revectorization_job_authorizations (state, updated_at, job_id);

CREATE TRIGGER memory_revectorization_job_authorizations_insert_lifecycle_guard
BEFORE INSERT ON memory_revectorization_job_authorizations
WHEN NEW.state != 'active'
    OR NEW.acquisition_generation != 0
    OR NEW.last_acquired_at IS NOT NULL
    OR NEW.cancel_requested_at IS NOT NULL
    OR NEW.cutover_reserved_at IS NOT NULL
    OR NEW.invalidated_at IS NOT NULL
    OR NEW.created_at IS NOT NEW.updated_at
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization authorization must begin active');
END;

CREATE TRIGGER memory_revectorization_job_authorizations_insert_job_guard
BEFORE INSERT ON memory_revectorization_job_authorizations
WHEN NOT EXISTS (
    SELECT 1
    FROM jobs
    WHERE jobs.id = NEW.job_id
        AND jobs.job_type = 'memory.revectorize.v1'
        AND jobs.state IN ('queued', 'running')
        AND json_extract(jobs.payload_json, '$.schema_id')
            = 'memory.revectorize.job_metadata.v1'
        AND json_extract(jobs.payload_json, '$.job_type') = 'memory.revectorize.v1'
        AND json_extract(jobs.payload_json, '$.provider.provider_id') = NEW.provider_id
        AND json_extract(jobs.payload_json, '$.provider.provider_plugin_id')
            = NEW.provider_plugin_id
        AND json_extract(jobs.payload_json, '$.provider.activated_manifest_digest')
            = NEW.provider_activated_manifest_digest
        AND json_extract(jobs.payload_json, '$.provider.runtime_artifact_revision')
            = NEW.provider_runtime_artifact_revision
        AND json_extract(jobs.payload_json, '$.memory_scope.memory_scope_id')
            = NEW.memory_scope_id
        AND json_extract(jobs.payload_json, '$.memory_scope.digest')
            = NEW.memory_scope_digest
        AND json_extract(jobs.payload_json, '$.target_embedding.provider.provider_id')
            = json_extract(NEW.authorization_json, '$.target_embedding.provider.provider_id')
        AND json_extract(jobs.payload_json, '$.target_embedding.provider.provider_plugin_id')
            = json_extract(
                NEW.authorization_json,
                '$.target_embedding.provider.provider_plugin_id'
            )
        AND json_extract(
            jobs.payload_json,
            '$.target_embedding.provider.activated_manifest_digest'
        ) = json_extract(
            NEW.authorization_json,
            '$.target_embedding.provider.activated_manifest_digest'
        )
        AND json_extract(
            jobs.payload_json,
            '$.target_embedding.provider.runtime_artifact_revision'
        ) = json_extract(
            NEW.authorization_json,
            '$.target_embedding.provider.runtime_artifact_revision'
        )
        AND json_extract(jobs.payload_json, '$.target_embedding.provider.provider_class')
            = json_extract(
                NEW.authorization_json,
                '$.target_embedding.provider.provider_class'
            )
        AND json_extract(jobs.payload_json, '$.target_embedding.model.model_id')
            = json_extract(NEW.authorization_json, '$.target_embedding.model.model_id')
        AND json_extract(jobs.payload_json, '$.target_embedding.vector_space.schema_id')
            = json_extract(
                NEW.authorization_json,
                '$.target_embedding.vector_space.schema_id'
            )
        AND json_extract(jobs.payload_json, '$.target_embedding.vector_space.digest')
            = json_extract(
                NEW.authorization_json,
                '$.target_embedding.vector_space.digest'
            )
        AND json_extract(jobs.payload_json, '$.target_embedding.data_egress.class')
            = json_extract(NEW.authorization_json, '$.target_embedding.data_egress.class')
        AND json_extract(
            jobs.payload_json,
            '$.target_embedding.connection.connection_type_id'
        ) IS json_extract(
            NEW.authorization_json,
            '$.target_embedding.connection.connection_type_id'
        )
        AND json_extract(
            jobs.payload_json,
            '$.target_embedding.connection.connection_type_digest'
        ) = json_extract(
            NEW.authorization_json,
            '$.target_embedding.connection.connection_type_digest'
        )
        AND json_extract(jobs.payload_json, '$.target_embedding.binding.schema_id')
            = json_extract(NEW.authorization_json, '$.target_embedding.binding.schema_id')
        AND json_extract(jobs.payload_json, '$.target_embedding.binding.digest')
            = json_extract(NEW.authorization_json, '$.target_embedding.binding.digest')
        AND json_extract(jobs.payload_json, '$.target_embedding.authority_scope.schema_id')
            = json_extract(
                NEW.authorization_json,
                '$.target_embedding.authority_scope.schema_id'
            )
        AND json_extract(jobs.payload_json, '$.target_embedding.authority_scope.digest')
            = json_extract(
                NEW.authorization_json,
                '$.target_embedding.authority_scope.digest'
            )
        AND json_extract(jobs.payload_json, '$.desired_settings_revision')
            = json_extract(NEW.authorization_json, '$.desired_settings_revision')
        AND json_extract(jobs.payload_json, '$.authority_scope.schema_id')
            = NEW.authority_scope_schema_id
        AND json_extract(jobs.payload_json, '$.authority_scope.digest')
            = NEW.authority_scope_digest
        AND json_extract(jobs.payload_json, '$.binding.schema_id') = NEW.binding_schema_id
        AND json_extract(jobs.payload_json, '$.binding.digest') = NEW.binding_digest
)
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization authorization Job mismatch');
END;

CREATE TRIGGER memory_revectorization_job_authorizations_no_delete
BEFORE DELETE ON memory_revectorization_job_authorizations
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization authorizations cannot be deleted');
END;

CREATE TRIGGER memory_revectorization_job_authorizations_identity_immutable
BEFORE UPDATE ON memory_revectorization_job_authorizations
WHEN NEW.job_id IS NOT OLD.job_id
    OR NEW.authorization_json IS NOT OLD.authorization_json
    OR NEW.authorization_digest IS NOT OLD.authorization_digest
    OR NEW.provider_id IS NOT OLD.provider_id
    OR NEW.provider_plugin_id IS NOT OLD.provider_plugin_id
    OR NEW.provider_activated_manifest_digest IS NOT OLD.provider_activated_manifest_digest
    OR NEW.provider_runtime_artifact_revision IS NOT OLD.provider_runtime_artifact_revision
    OR NEW.memory_scope_id IS NOT OLD.memory_scope_id
    OR NEW.memory_scope_digest IS NOT OLD.memory_scope_digest
    OR NEW.authority_scope_schema_id IS NOT OLD.authority_scope_schema_id
    OR NEW.authority_scope_digest IS NOT OLD.authority_scope_digest
    OR NEW.binding_schema_id IS NOT OLD.binding_schema_id
    OR NEW.binding_digest IS NOT OLD.binding_digest
    OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization authorization identity is immutable');
END;

CREATE TRIGGER memory_revectorization_job_authorizations_state_transition_guard
BEFORE UPDATE OF state ON memory_revectorization_job_authorizations
WHEN NOT (
    OLD.state = 'active'
    AND NEW.state IN ('cancel_requested', 'invalidated')
) AND NOT (
    OLD.state = 'active'
    AND NEW.state = 'cutover_reserved'
    AND EXISTS (
        SELECT 1
        FROM settings
        WHERE settings.scope_type = 'plugin'
            AND settings.scope_id = OLD.provider_plugin_id
            AND settings.key = 'kernel.plugin_settings.document.v1'
            AND json_valid(settings.value_json)
            AND json_type(settings.value_json) = 'object'
            AND json_type(settings.value_json, '$.revision') = 'text'
            AND json_extract(settings.value_json, '$.revision') = json_extract(
                OLD.authorization_json,
                '$.desired_settings_revision'
            )
    )
) AND NOT (
    OLD.state IN ('cancel_requested', 'cutover_reserved')
    AND NEW.state = 'invalidated'
)
BEGIN
    SELECT RAISE(ABORT, 'invalid Memory revectorization authorization transition');
END;

CREATE TRIGGER memory_revectorization_job_authorizations_lifecycle_timestamp_guard
BEFORE UPDATE OF cancel_requested_at, cutover_reserved_at, invalidated_at
ON memory_revectorization_job_authorizations
WHEN NOT (
    OLD.state = 'active'
    AND NEW.state = 'cancel_requested'
    AND OLD.cancel_requested_at IS NULL
    AND NEW.cancel_requested_at IS NOT NULL
    AND NEW.cutover_reserved_at IS NULL
    AND NEW.invalidated_at IS NULL
) AND NOT (
    OLD.state = 'active'
    AND NEW.state = 'cutover_reserved'
    AND OLD.cutover_reserved_at IS NULL
    AND NEW.cancel_requested_at IS NULL
    AND NEW.cutover_reserved_at IS NOT NULL
    AND NEW.invalidated_at IS NULL
) AND NOT (
    OLD.state IN ('active', 'cancel_requested', 'cutover_reserved')
    AND NEW.state = 'invalidated'
    AND NEW.cancel_requested_at IS OLD.cancel_requested_at
    AND NEW.cutover_reserved_at IS OLD.cutover_reserved_at
    AND OLD.invalidated_at IS NULL
    AND NEW.invalidated_at IS NOT NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid Memory revectorization authorization timestamps');
END;

CREATE TRIGGER memory_revectorization_job_authorizations_acquisition_guard
BEFORE UPDATE OF acquisition_generation, last_acquired_at
ON memory_revectorization_job_authorizations
WHEN NOT (
    OLD.state != 'invalidated'
    AND NEW.state = OLD.state
    AND NEW.acquisition_generation = OLD.acquisition_generation + 1
    AND NEW.last_acquired_at IS NOT NULL
    AND NEW.cancel_requested_at IS OLD.cancel_requested_at
    AND NEW.cutover_reserved_at IS OLD.cutover_reserved_at
    AND NEW.invalidated_at IS OLD.invalidated_at
)
BEGIN
    SELECT RAISE(ABORT, 'invalid Memory revectorization authorization acquisition');
END;

CREATE TRIGGER jobs_memory_revectorization_authorization_identity_guard
BEFORE UPDATE OF id, job_type, payload_json ON jobs
WHEN EXISTS (
    SELECT 1
    FROM memory_revectorization_job_authorizations
    WHERE job_id = OLD.id
) AND (
    NEW.id IS NOT OLD.id
    OR NEW.job_type IS NOT OLD.job_type
    OR NEW.payload_json IS NOT OLD.payload_json
)
BEGIN
    SELECT RAISE(ABORT, 'authorized Memory revectorization Job identity is immutable');
END;

CREATE TRIGGER jobs_memory_revectorization_authorization_terminal_guard
BEFORE UPDATE OF state ON jobs
WHEN (OLD.job_type = 'memory.revectorize.v1' OR NEW.job_type = 'memory.revectorize.v1')
    AND NEW.state IN ('completed', 'failed', 'cancelled')
    AND NOT EXISTS (
        SELECT 1
        FROM memory_revectorization_job_authorizations
        WHERE job_id = OLD.id
            AND state = 'invalidated'
    )
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization authorization must be invalidated first');
END;

CREATE TRIGGER jobs_memory_revectorization_terminal_insert_guard
BEFORE INSERT ON jobs
WHEN NEW.job_type = 'memory.revectorize.v1'
    AND NEW.state IN ('completed', 'failed', 'cancelled')
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization Job cannot begin terminal');
END;

CREATE TRIGGER settings_memory_revectorization_cutover_update_guard
BEFORE UPDATE OF scope_type, scope_id, key, value_json ON settings
WHEN (
    (
        OLD.scope_type = 'plugin'
        AND OLD.key = 'kernel.plugin_settings.document.v1'
        AND EXISTS (
            SELECT 1
            FROM memory_revectorization_job_authorizations
            WHERE provider_plugin_id = OLD.scope_id
                AND state = 'cutover_reserved'
        )
    ) OR (
        NEW.scope_type = 'plugin'
        AND NEW.key = 'kernel.plugin_settings.document.v1'
        AND EXISTS (
            SELECT 1
            FROM memory_revectorization_job_authorizations
            WHERE provider_plugin_id = NEW.scope_id
                AND state = 'cutover_reserved'
        )
    )
)
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization cutover reserves plugin settings');
END;

CREATE TRIGGER settings_memory_revectorization_cutover_insert_guard
BEFORE INSERT ON settings
WHEN NEW.scope_type = 'plugin'
    AND NEW.key = 'kernel.plugin_settings.document.v1'
    AND EXISTS (
        SELECT 1
        FROM memory_revectorization_job_authorizations
        WHERE provider_plugin_id = NEW.scope_id
            AND state = 'cutover_reserved'
    )
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization cutover reserves plugin settings');
END;

CREATE TRIGGER settings_memory_revectorization_cutover_delete_guard
BEFORE DELETE ON settings
WHEN OLD.scope_type = 'plugin'
    AND OLD.key = 'kernel.plugin_settings.document.v1'
    AND EXISTS (
        SELECT 1
        FROM memory_revectorization_job_authorizations
        WHERE provider_plugin_id = OLD.scope_id
            AND state = 'cutover_reserved'
    )
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization cutover reserves plugin settings');
END;
