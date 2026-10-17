-- Core-owned non-bearer Memory Job custody. The Memory corpus remains plugin-private.
-- All application mutations join the namespace's serialized Core unit of work.
CREATE TABLE memory_revectorization_job_authorizations (
    creation_order BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE,
    job_id TEXT COLLATE "C" NOT NULL PRIMARY KEY REFERENCES jobs(id) CHECK (job_id <> '' AND job_id = btrim(job_id)),
    provider_id TEXT COLLATE "C" NOT NULL CHECK (provider_id <> '' AND provider_id = btrim(provider_id)),
    provider_plugin_id TEXT COLLATE "C" NOT NULL CHECK (provider_plugin_id <> '' AND provider_plugin_id = btrim(provider_plugin_id)),
    memory_scope_id TEXT COLLATE "C" NOT NULL CHECK (memory_scope_id <> '' AND memory_scope_id = btrim(memory_scope_id)),
    created_at TEXT COLLATE "C" NOT NULL CHECK (created_at <> '' AND created_at = btrim(created_at)),
    updated_at TEXT COLLATE "C" NOT NULL CHECK (updated_at <> '' AND updated_at = btrim(updated_at)),
    authorization_digest TEXT COLLATE "C" NOT NULL CHECK (authorization_digest ~ '^sha256:[0-9a-f]{64}$'),
    provider_activated_manifest_digest TEXT COLLATE "C" NOT NULL CHECK (provider_activated_manifest_digest ~ '^sha256:[0-9a-f]{64}$'),
    provider_runtime_artifact_revision TEXT COLLATE "C" NOT NULL CHECK (provider_runtime_artifact_revision ~ '^sha256:[0-9a-f]{64}$'),
    memory_scope_digest TEXT COLLATE "C" NOT NULL CHECK (memory_scope_digest ~ '^sha256:[0-9a-f]{64}$'),
    authority_scope_digest TEXT COLLATE "C" NOT NULL CHECK (authority_scope_digest ~ '^sha256:[0-9a-f]{64}$'),
    binding_digest TEXT COLLATE "C" NOT NULL CHECK (binding_digest ~ '^sha256:[0-9a-f]{64}$'),
    last_acquired_at TEXT COLLATE "C" CHECK (last_acquired_at IS NULL OR (last_acquired_at <> '' AND last_acquired_at = btrim(last_acquired_at))),
    cancel_requested_at TEXT COLLATE "C" CHECK (cancel_requested_at IS NULL OR (cancel_requested_at <> '' AND cancel_requested_at = btrim(cancel_requested_at))),
    cutover_reserved_at TEXT COLLATE "C" CHECK (cutover_reserved_at IS NULL OR (cutover_reserved_at <> '' AND cutover_reserved_at = btrim(cutover_reserved_at))),
    invalidated_at TEXT COLLATE "C" CHECK (invalidated_at IS NULL OR (invalidated_at <> '' AND invalidated_at = btrim(invalidated_at))),
    authority_scope_schema_id TEXT NOT NULL CHECK (authority_scope_schema_id = 'memory.revectorize.authority_scope.v1'),
    binding_schema_id TEXT NOT NULL CHECK (binding_schema_id = 'memory.revectorize.binding.v1'),
    authorization_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('active', 'cancel_requested', 'cutover_reserved', 'invalidated')),
    acquisition_generation BIGINT NOT NULL DEFAULT 0 CHECK (acquisition_generation >= 0),
    CHECK ((acquisition_generation = 0 AND last_acquired_at IS NULL)
        OR (acquisition_generation > 0 AND last_acquired_at IS NOT NULL)),
    CHECK ((state = 'active' AND cancel_requested_at IS NULL
            AND cutover_reserved_at IS NULL AND invalidated_at IS NULL)
        OR (state = 'cancel_requested' AND cancel_requested_at IS NOT NULL
            AND cutover_reserved_at IS NULL AND invalidated_at IS NULL)
        OR (state = 'cutover_reserved' AND cancel_requested_at IS NULL
            AND cutover_reserved_at IS NOT NULL AND invalidated_at IS NULL)
        OR (state = 'invalidated' AND invalidated_at IS NOT NULL
            AND NOT (cancel_requested_at IS NOT NULL AND cutover_reserved_at IS NOT NULL))),
    CHECK ((jsonb_typeof(authorization_json::jsonb) = 'object'
        AND authorization_json::jsonb->>'schema_id' = 'memory.revectorize.job_authorization.v1'
        AND authorization_json::jsonb->>'job_type' = 'memory.revectorize.v1'
        AND (authorization_json::jsonb #>> '{job_id}') COLLATE "C" = job_id
        AND (authorization_json::jsonb #>> '{provider,provider_id}') COLLATE "C" = provider_id
        AND (authorization_json::jsonb #>> '{provider,provider_plugin_id}') COLLATE "C" = provider_plugin_id
        AND (authorization_json::jsonb #>> '{provider,activated_manifest_digest}') COLLATE "C" = provider_activated_manifest_digest
        AND (authorization_json::jsonb #>> '{provider,runtime_artifact_revision}') COLLATE "C" = provider_runtime_artifact_revision
        AND (authorization_json::jsonb #>> '{memory_scope,memory_scope_id}') COLLATE "C" = memory_scope_id
        AND (authorization_json::jsonb #>> '{memory_scope,digest}') COLLATE "C" = memory_scope_digest
        AND (authorization_json::jsonb #>> '{authority_scope,schema_id}') COLLATE "C" = authority_scope_schema_id
        AND (authorization_json::jsonb #>> '{authority_scope,digest}') COLLATE "C" = authority_scope_digest
        AND (authorization_json::jsonb #>> '{binding,schema_id}') COLLATE "C" = binding_schema_id
        AND (authorization_json::jsonb #>> '{binding,digest}') COLLATE "C" = binding_digest
    ) IS TRUE)
);
CREATE UNIQUE INDEX memory_one_live_build_per_corpus
ON memory_revectorization_job_authorizations (provider_plugin_id, memory_scope_id)
WHERE state <> 'invalidated';
CREATE INDEX memory_authorizations_state
ON memory_revectorization_job_authorizations (state, updated_at, job_id);
CREATE INDEX memory_authorizations_latest
ON memory_revectorization_job_authorizations (provider_id, memory_scope_id, created_at DESC, creation_order DESC);

CREATE FUNCTION memory_authorization_insert_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.state <> 'active' OR NEW.acquisition_generation <> 0
        OR NEW.last_acquired_at IS NOT NULL OR NEW.cancel_requested_at IS NOT NULL
        OR NEW.cutover_reserved_at IS NOT NULL OR NEW.invalidated_at IS NOT NULL
        OR NEW.created_at IS DISTINCT FROM NEW.updated_at THEN
        RAISE EXCEPTION 'Memory authorization must begin active' USING ERRCODE = '23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM jobs WHERE id = NEW.job_id AND job_type = 'memory.revectorize.v1'
          AND state IN ('queued', 'running')
          AND payload_json::jsonb->>'schema_id' = 'memory.revectorize.job_metadata.v1'
          AND payload_json::jsonb->'job_type' = NEW.authorization_json::jsonb->'job_type'
          AND payload_json::jsonb->'provider' = NEW.authorization_json::jsonb->'provider'
          AND payload_json::jsonb->'memory_scope' = NEW.authorization_json::jsonb->'memory_scope'
          AND payload_json::jsonb->'target_embedding' = NEW.authorization_json::jsonb->'target_embedding'
          AND payload_json::jsonb->'desired_settings_revision' = NEW.authorization_json::jsonb->'desired_settings_revision'
          AND payload_json::jsonb->'binding' = NEW.authorization_json::jsonb->'binding'
          AND payload_json::jsonb->'authority_scope' = NEW.authorization_json::jsonb->'authority_scope'
    ) THEN
        RAISE EXCEPTION 'Memory authorization Job mismatch' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER memory_authorization_insert_guard BEFORE INSERT
ON memory_revectorization_job_authorizations
FOR EACH ROW EXECUTE FUNCTION memory_authorization_insert_guard();

CREATE FUNCTION memory_authorization_identity_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Memory authorizations cannot be deleted' USING ERRCODE = '23514';
    END IF;
    IF (to_jsonb(NEW) - ARRAY['state','acquisition_generation','updated_at',
            'last_acquired_at','cancel_requested_at','cutover_reserved_at','invalidated_at'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['state','acquisition_generation','updated_at',
            'last_acquired_at','cancel_requested_at','cutover_reserved_at','invalidated_at']) THEN
        RAISE EXCEPTION 'Memory authorization identity is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER memory_authorization_identity_guard BEFORE UPDATE OR DELETE
ON memory_revectorization_job_authorizations
FOR EACH ROW EXECUTE FUNCTION memory_authorization_identity_guard();

CREATE FUNCTION memory_authorization_transition_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT (OLD.state = 'active' AND NEW.state IN ('cancel_requested', 'invalidated'))
       AND NOT (OLD.state IN ('cancel_requested', 'cutover_reserved') AND NEW.state = 'invalidated')
       AND NOT (OLD.state = 'active' AND NEW.state = 'cutover_reserved' AND EXISTS (
          SELECT 1 FROM settings WHERE scope_type = 'plugin' AND scope_id = OLD.provider_plugin_id
            AND key = 'kernel.plugin_settings.document.v1'
            AND jsonb_typeof(value_json::jsonb) = 'object'
            AND jsonb_typeof(value_json::jsonb->'revision') = 'string'
            AND (value_json::jsonb->>'revision') COLLATE "C" =
                (OLD.authorization_json::jsonb->>'desired_settings_revision') COLLATE "C"
       )) THEN
        RAISE EXCEPTION 'invalid Memory authorization transition' USING ERRCODE = '23514';
    END IF;
    IF NEW.acquisition_generation IS DISTINCT FROM OLD.acquisition_generation
       OR NEW.last_acquired_at IS DISTINCT FROM OLD.last_acquired_at THEN
        RAISE EXCEPTION 'Memory transition cannot acquire authority' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER memory_authorization_transition_guard BEFORE UPDATE OF state
ON memory_revectorization_job_authorizations
FOR EACH ROW EXECUTE FUNCTION memory_authorization_transition_guard();

CREATE FUNCTION memory_authorization_timestamp_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT (OLD.state = 'active' AND NEW.state = 'cancel_requested'
        AND OLD.cancel_requested_at IS NULL AND NEW.cancel_requested_at IS NOT NULL
        AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
       AND NOT (OLD.state = 'active' AND NEW.state = 'cutover_reserved'
        AND OLD.cutover_reserved_at IS NULL AND NEW.cutover_reserved_at IS NOT NULL
        AND NEW.cancel_requested_at IS NULL AND NEW.invalidated_at IS NULL)
       AND NOT (OLD.state IN ('active', 'cancel_requested', 'cutover_reserved')
        AND NEW.state = 'invalidated' AND OLD.invalidated_at IS NULL
        AND NEW.invalidated_at IS NOT NULL
        AND NEW.cancel_requested_at IS NOT DISTINCT FROM OLD.cancel_requested_at
        AND NEW.cutover_reserved_at IS NOT DISTINCT FROM OLD.cutover_reserved_at) THEN
        RAISE EXCEPTION 'invalid Memory authorization timestamps' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER memory_authorization_timestamp_guard
BEFORE UPDATE OF cancel_requested_at, cutover_reserved_at, invalidated_at
ON memory_revectorization_job_authorizations
FOR EACH ROW EXECUTE FUNCTION memory_authorization_timestamp_guard();

CREATE FUNCTION memory_authorization_acquisition_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT (OLD.state <> 'invalidated' AND NEW.state = OLD.state
        AND NEW.acquisition_generation = OLD.acquisition_generation + 1
        AND NEW.last_acquired_at IS NOT NULL
        AND NEW.cancel_requested_at IS NOT DISTINCT FROM OLD.cancel_requested_at
        AND NEW.cutover_reserved_at IS NOT DISTINCT FROM OLD.cutover_reserved_at
        AND NEW.invalidated_at IS NOT DISTINCT FROM OLD.invalidated_at
        AND EXISTS (SELECT 1 FROM jobs WHERE id = OLD.job_id
            AND job_type = 'memory.revectorize.v1' AND state IN ('queued', 'running'))) THEN
        RAISE EXCEPTION 'invalid Memory authorization acquisition' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER memory_authorization_acquisition_guard
BEFORE UPDATE OF acquisition_generation, last_acquired_at
ON memory_revectorization_job_authorizations
FOR EACH ROW EXECUTE FUNCTION memory_authorization_acquisition_guard();

CREATE FUNCTION memory_job_identity_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM memory_revectorization_job_authorizations WHERE job_id = OLD.id)
       AND (NEW.id IS DISTINCT FROM OLD.id OR NEW.job_type IS DISTINCT FROM OLD.job_type
            OR NEW.payload_json IS DISTINCT FROM OLD.payload_json) THEN
        RAISE EXCEPTION 'authorized Memory Job identity is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER memory_job_identity_guard BEFORE UPDATE OF id, job_type, payload_json ON jobs
FOR EACH ROW EXECUTE FUNCTION memory_job_identity_guard();

CREATE FUNCTION memory_job_terminal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.state IN ('completed', 'failed', 'cancelled') THEN
        IF TG_OP = 'INSERT' AND NEW.job_type = 'memory.revectorize.v1' THEN
            RAISE EXCEPTION 'Memory Job cannot begin terminal' USING ERRCODE = '23514';
        ELSIF TG_OP = 'UPDATE'
          AND (OLD.job_type = 'memory.revectorize.v1' OR NEW.job_type = 'memory.revectorize.v1')
          AND NOT EXISTS (SELECT 1 FROM memory_revectorization_job_authorizations
                          WHERE job_id = OLD.id AND state = 'invalidated') THEN
            RAISE EXCEPTION 'Memory authorization must be invalidated first' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER memory_job_terminal_guard BEFORE INSERT OR UPDATE OF state ON jobs
FOR EACH ROW EXECUTE FUNCTION memory_job_terminal_guard();

CREATE FUNCTION memory_cutover_settings_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') AND OLD.scope_type = 'plugin'
       AND OLD.key = 'kernel.plugin_settings.document.v1'
       AND EXISTS (SELECT 1 FROM memory_revectorization_job_authorizations
                   WHERE provider_plugin_id = OLD.scope_id AND state = 'cutover_reserved') THEN
        RAISE EXCEPTION 'Memory cutover reserves plugin settings' USING ERRCODE = '23514';
    END IF;
    IF TG_OP IN ('UPDATE', 'INSERT') AND NEW.scope_type = 'plugin'
       AND NEW.key = 'kernel.plugin_settings.document.v1'
       AND EXISTS (SELECT 1 FROM memory_revectorization_job_authorizations
                   WHERE provider_plugin_id = NEW.scope_id AND state = 'cutover_reserved') THEN
        RAISE EXCEPTION 'Memory cutover reserves plugin settings' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER memory_cutover_settings_guard
BEFORE INSERT OR DELETE OR UPDATE OF scope_type, scope_id, key, value_json ON settings
FOR EACH ROW EXECUTE FUNCTION memory_cutover_settings_guard();
