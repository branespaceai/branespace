CREATE TABLE model_embedding_target_presets (
    preset_id TEXT PRIMARY KEY CHECK (
        typeof(preset_id) = 'text'
        AND length(preset_id) = 45
        AND substr(preset_id, 1, 13) = 'embed_preset_'
        AND substr(preset_id, 14) NOT GLOB '*[^0123456789abcdef]*'
    ),
    display_name TEXT NOT NULL CHECK (
        typeof(display_name) = 'text'
        AND length(CAST(display_name AS BLOB)) BETWEEN 1 AND 128
        AND display_name = trim(display_name)
        AND instr(display_name, char(0)) = 0
    ),
    embedding_provider_id TEXT NOT NULL CHECK (
        typeof(embedding_provider_id) = 'text'
        AND length(CAST(embedding_provider_id AS BLOB)) BETWEEN 1 AND 255
        AND embedding_provider_id = trim(embedding_provider_id)
        AND instr(embedding_provider_id, char(0)) = 0
    ),
    embedding_provider_plugin_id TEXT NOT NULL CHECK (
        typeof(embedding_provider_plugin_id) = 'text'
        AND length(CAST(embedding_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
        AND embedding_provider_plugin_id = trim(embedding_provider_plugin_id)
        AND instr(embedding_provider_plugin_id, char(0)) = 0
    ),
    embedding_model_id TEXT NOT NULL CHECK (
        typeof(embedding_model_id) = 'text'
        AND length(CAST(embedding_model_id AS BLOB)) BETWEEN 1 AND 255
        AND embedding_model_id = trim(embedding_model_id)
        AND instr(embedding_model_id, char(0)) = 0
    ),
    revision TEXT NOT NULL UNIQUE CHECK (
        typeof(revision) = 'text'
        AND length(revision) = 36
        AND substr(revision, 1, 4) = 'rev_'
        AND substr(revision, 5) NOT GLOB '*[^0123456789abcdef]*'
    ),
    status TEXT NOT NULL CHECK (status IN ('active', 'deleted')),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    updated_at TEXT NOT NULL CHECK (
        typeof(updated_at) = 'text'
        AND updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    deleted_at TEXT CHECK (
        deleted_at IS NULL
        OR (
            typeof(deleted_at) = 'text'
            AND deleted_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
        )
    ),
    CHECK (updated_at >= created_at),
    CHECK (
        (status = 'active' AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at IS NOT NULL AND deleted_at >= created_at)
    )
);

CREATE INDEX model_embedding_target_presets_status_updated_idx
ON model_embedding_target_presets (status, updated_at, preset_id);

CREATE TABLE model_embedding_target_preset_default (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    preset_id TEXT NOT NULL REFERENCES model_embedding_target_presets(preset_id),
    preset_revision TEXT NOT NULL CHECK (
        typeof(preset_revision) = 'text'
        AND length(preset_revision) = 36
        AND substr(preset_revision, 1, 4) = 'rev_'
        AND substr(preset_revision, 5) NOT GLOB '*[^0123456789abcdef]*'
    ),
    set_at TEXT NOT NULL CHECK (
        typeof(set_at) = 'text'
        AND set_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    )
);
