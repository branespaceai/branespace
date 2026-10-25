-- Fresh-install baseline: memory.
-- Definitions preserve the completed private pre-release schema.

CREATE TABLE memory_corpus_active (
    scope_key TEXT NOT NULL PRIMARY KEY,
    generation_pin TEXT NOT NULL,
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
) STRICT;

CREATE TABLE memory_corpus_forget_actions (
    action_key TEXT NOT NULL PRIMARY KEY,
    scope_key TEXT NOT NULL,
    action_id TEXT NOT NULL,
    memory_id TEXT NOT NULL,
    expected_revision INTEGER NOT NULL CHECK(expected_revision BETWEEN 1 AND 9007199254740991),
    outcome TEXT NOT NULL CHECK(outcome IN ('forgotten','already_forgotten','not_found','revision_conflict')),
    UNIQUE(action_key,scope_key,memory_id,expected_revision,outcome),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
) STRICT;

CREATE TRIGGER memory_corpus_immutable_4_delete BEFORE DELETE ON memory_corpus_forget_actions BEGIN SELECT RAISE(ABORT,'Memory facts are immutable'); END;

CREATE TRIGGER memory_corpus_immutable_4_update BEFORE UPDATE ON memory_corpus_forget_actions BEGIN SELECT RAISE(ABORT,'Memory facts are immutable'); END;

CREATE TABLE memory_corpus_generations (
    scope_key TEXT NOT NULL,
    generation_pin TEXT NOT NULL,
    space_digest TEXT NOT NULL,
    desired_settings_revision TEXT NOT NULL,
    origin_observation_id TEXT,
    origin_job_id TEXT,
    CHECK ((origin_observation_id IS NOT NULL AND origin_job_id IS NULL) OR (origin_observation_id IS NULL AND origin_job_id IS NOT NULL)),
    FOREIGN KEY(origin_job_id) REFERENCES jobs(id),
    UNIQUE(scope_key,generation_pin,origin_job_id),
    PRIMARY KEY(scope_key,generation_pin),
    FOREIGN KEY(scope_key,origin_observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(space_digest) REFERENCES relevance_vector_spaces(space_digest)
) STRICT;

CREATE UNIQUE INDEX memory_corpus_generation_job ON memory_corpus_generations(origin_job_id);

CREATE TRIGGER memory_corpus_immutable_0 BEFORE UPDATE ON memory_corpus_generations BEGIN SELECT RAISE(ABORT,'Memory facts are immutable'); END;

CREATE TABLE memory_corpus_items (
    scope_key TEXT NOT NULL,
    memory_id TEXT NOT NULL,
    current_revision INTEGER NOT NULL,
    PRIMARY KEY(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,current_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
) STRICT;

CREATE TABLE memory_corpus_observations (
    scope_key TEXT NOT NULL,
    observation_id TEXT NOT NULL,
    operation_binding_digest TEXT NOT NULL,
    causal_exclusion_id TEXT NOT NULL,
    disposition TEXT NOT NULL CHECK(disposition IN ('reserved','retained','declined')),
    PRIMARY KEY(scope_key,observation_id),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
) STRICT;

CREATE TABLE memory_corpus_rebuilds (
    job_id TEXT NOT NULL PRIMARY KEY,
    scope_key TEXT NOT NULL,
    source_generation_pin TEXT NOT NULL,
    target_generation_pin TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('building','ready','promoted','abandoned')),
    source_high_water INTEGER NOT NULL CHECK(source_high_water>=0),
    checkpoint_sequence INTEGER NOT NULL CHECK(checkpoint_sequence>=0),
    last_memory_id TEXT,
    promotion_high_water INTEGER,
    CHECK(source_generation_pin<>target_generation_pin),
    CHECK((checkpoint_sequence=0 AND last_memory_id IS NULL) OR (checkpoint_sequence>0 AND last_memory_id IS NOT NULL)),
    CHECK((state='promoted' AND promotion_high_water IS NOT NULL AND promotion_high_water>=source_high_water AND promotion_high_water=checkpoint_sequence) OR (state<>'promoted' AND promotion_high_water IS NULL)),
    FOREIGN KEY(job_id) REFERENCES jobs(id),
    FOREIGN KEY(scope_key,source_generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin),
    FOREIGN KEY(scope_key,target_generation_pin,job_id) REFERENCES memory_corpus_generations(scope_key,generation_pin,origin_job_id),
    FOREIGN KEY(scope_key,last_memory_id) REFERENCES memory_corpus_items(scope_key,memory_id)
) STRICT;

CREATE TRIGGER memory_corpus_rebuild_guard BEFORE UPDATE ON memory_corpus_rebuilds WHEN NEW.job_id<>OLD.job_id OR NEW.scope_key<>OLD.scope_key OR NEW.source_generation_pin<>OLD.source_generation_pin OR NEW.target_generation_pin<>OLD.target_generation_pin OR NEW.source_high_water<>OLD.source_high_water OR OLD.state IN ('promoted','abandoned') OR NOT ((OLD.state='building' AND NEW.state IN ('building','ready','abandoned')) OR (OLD.state='ready' AND NEW.state IN ('promoted','abandoned'))) OR NEW.checkpoint_sequence<OLD.checkpoint_sequence OR (OLD.state='ready' AND (NEW.checkpoint_sequence<>OLD.checkpoint_sequence OR COALESCE(NEW.last_memory_id,'-')<>COALESCE(OLD.last_memory_id,'-'))) OR (NEW.checkpoint_sequence=OLD.checkpoint_sequence AND OLD.last_memory_id IS NOT NULL AND (NEW.last_memory_id IS NULL OR NEW.last_memory_id<OLD.last_memory_id)) BEGIN SELECT RAISE(ABORT,'Memory rebuild transition conflicts'); END;

CREATE TRIGGER memory_corpus_rebuild_no_delete BEFORE DELETE ON memory_corpus_rebuilds BEGIN SELECT RAISE(ABORT,'Memory rebuild receipt is retained'); END;

CREATE TABLE memory_corpus_retentions (
    mutation_sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_key TEXT NOT NULL,
    observation_id TEXT NOT NULL,
    generation_pin TEXT NOT NULL,
    proposition_count INTEGER NOT NULL CHECK(proposition_count BETWEEN 1 AND 8),
    UNIQUE(scope_key,observation_id),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
) STRICT;

CREATE INDEX memory_corpus_retention_scan ON memory_corpus_retentions(scope_key,mutation_sequence);

CREATE TRIGGER memory_corpus_immutable_1 BEFORE UPDATE ON memory_corpus_retentions BEGIN SELECT RAISE(ABORT,'Memory facts are immutable'); END;

CREATE TABLE memory_corpus_revisions (
    scope_key TEXT NOT NULL,
    memory_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 9007199254740991),
    observation_id TEXT NOT NULL,
    proposition_ordinal INTEGER NOT NULL CHECK(proposition_ordinal BETWEEN 0 AND 7),
    proposition_text TEXT NOT NULL,
    PRIMARY KEY(scope_key,memory_id,revision),
    UNIQUE(scope_key,observation_id,proposition_ordinal),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_retentions(scope_key,observation_id)
) STRICT;

CREATE TRIGGER memory_corpus_immutable_2 BEFORE UPDATE ON memory_corpus_revisions BEGIN SELECT RAISE(ABORT,'Memory facts are immutable'); END;

CREATE TABLE memory_corpus_scopes (
    scope_key TEXT NOT NULL PRIMARY KEY,
    plugin_id TEXT NOT NULL,
    memory_scope_id TEXT NOT NULL,
    write_revision INTEGER NOT NULL CHECK(write_revision>=0),
    UNIQUE(plugin_id,memory_scope_id)
) STRICT;

CREATE TABLE memory_corpus_tombstones (
    scope_key TEXT NOT NULL,
    memory_id TEXT NOT NULL,
    forgotten_revision INTEGER NOT NULL,
    action_key TEXT NOT NULL UNIQUE,
    outcome TEXT NOT NULL CHECK(outcome='forgotten'),
    PRIMARY KEY(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,forgotten_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision),
    FOREIGN KEY(action_key,scope_key,memory_id,forgotten_revision,outcome) REFERENCES memory_corpus_forget_actions(action_key,scope_key,memory_id,expected_revision,outcome)
) STRICT;

CREATE TRIGGER memory_corpus_immutable_5_delete BEFORE DELETE ON memory_corpus_tombstones BEGIN SELECT RAISE(ABORT,'Memory facts are immutable'); END;

CREATE TRIGGER memory_corpus_immutable_5_update BEFORE UPDATE ON memory_corpus_tombstones BEGIN SELECT RAISE(ABORT,'Memory facts are immutable'); END;

CREATE TABLE memory_corpus_vectors (
    scope_key TEXT NOT NULL,
    generation_pin TEXT NOT NULL,
    memory_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    vector_data BLOB NOT NULL,
    PRIMARY KEY(scope_key,generation_pin,memory_id,revision),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin),
    FOREIGN KEY(scope_key,memory_id,revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
) STRICT;

CREATE TRIGGER memory_corpus_immutable_3 BEFORE UPDATE ON memory_corpus_vectors BEGIN SELECT RAISE(ABORT,'Memory facts are immutable'); END;

CREATE TRIGGER memory_corpus_vector_dimensions BEFORE INSERT ON memory_corpus_vectors
WHEN NOT EXISTS(SELECT 1 FROM memory_corpus_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.scope_key=NEW.scope_key AND g.generation_pin=NEW.generation_pin AND length(NEW.vector_data)=s.dimensions*4)
BEGIN SELECT RAISE(ABORT,'Memory vector dimensions differ'); END;

CREATE TABLE memory_corpus_write_fences (
    scope_key TEXT NOT NULL PRIMARY KEY,
    job_id TEXT NOT NULL UNIQUE,
    phase TEXT NOT NULL CHECK(phase IN ('building','ready')),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key),
    FOREIGN KEY(job_id) REFERENCES jobs(id)
) STRICT;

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

CREATE INDEX memory_revectorization_job_authorizations_state_idx
ON memory_revectorization_job_authorizations (state, updated_at, job_id);

CREATE UNIQUE INDEX memory_revectorization_one_live_build_per_corpus_idx
ON memory_revectorization_job_authorizations (provider_plugin_id, memory_scope_id)
WHERE state != 'invalidated';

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

CREATE TRIGGER memory_revectorization_job_authorizations_no_delete
BEFORE DELETE ON memory_revectorization_job_authorizations
BEGIN
    SELECT RAISE(ABORT, 'Memory revectorization authorizations cannot be deleted');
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

