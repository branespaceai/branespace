-- Admit the current sequential preset family with a durable computer selection
-- identity. Historical v1-v4 rows retain their operation-affine resource
-- references exactly; no legacy reference is inferred or rebound by migration.

CREATE TABLE migration_0042_sequential_composition_preset_default AS
SELECT singleton, preset_id, preset_revision, set_at
FROM agent_run_sequential_composition_preset_default;

DROP TABLE agent_run_sequential_composition_preset_default;

CREATE TABLE agent_run_sequential_composition_presets_v0042 (
    preset_id TEXT PRIMARY KEY CHECK (
        typeof(preset_id) = 'text'
        AND length(preset_id) = 39
        AND substr(preset_id, 1, 7) = 'preset_'
        AND substr(preset_id, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    family TEXT NOT NULL CHECK (family IN (
        'agent.run.composition_preset.sequential_trusted_host.v1',
        'agent.run.composition_preset.sequential_trusted_host.v2',
        'agent.run.composition_preset.sequential_trusted_host.v3',
        'agent.run.composition_preset.sequential_trusted_host.v4',
        'agent.run.composition_preset.sequential_trusted_host.v5'
    )),
    display_name TEXT NOT NULL CHECK (
        typeof(display_name) = 'text'
        AND length(CAST(display_name AS BLOB)) BETWEEN 1 AND 128
        AND display_name = trim(display_name)
        AND instr(display_name, char(0)) = 0
    ),
    agent_provider_id TEXT NOT NULL CHECK (
        typeof(agent_provider_id) = 'text'
        AND length(CAST(agent_provider_id AS BLOB)) BETWEEN 1 AND 255
        AND agent_provider_id = trim(agent_provider_id)
        AND instr(agent_provider_id, char(0)) = 0
    ),
    agent_provider_plugin_id TEXT NOT NULL CHECK (
        typeof(agent_provider_plugin_id) = 'text'
        AND length(CAST(agent_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
        AND agent_provider_plugin_id = trim(agent_provider_plugin_id)
        AND instr(agent_provider_plugin_id, char(0)) = 0
    ),
    model_provider_id TEXT NOT NULL CHECK (
        typeof(model_provider_id) = 'text'
        AND length(CAST(model_provider_id AS BLOB)) BETWEEN 1 AND 255
        AND model_provider_id = trim(model_provider_id)
        AND instr(model_provider_id, char(0)) = 0
    ),
    model_provider_plugin_id TEXT NOT NULL CHECK (
        typeof(model_provider_plugin_id) = 'text'
        AND length(CAST(model_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
        AND model_provider_plugin_id = trim(model_provider_plugin_id)
        AND instr(model_provider_plugin_id, char(0)) = 0
    ),
    model_id TEXT NOT NULL CHECK (
        typeof(model_id) = 'text'
        AND length(CAST(model_id AS BLOB)) BETWEEN 1 AND 255
        AND model_id = trim(model_id)
        AND instr(model_id, char(0)) = 0
    ),
    memory_mode TEXT NOT NULL CHECK (memory_mode IN ('disabled', 'bound')),
    memory_plugin_id TEXT CHECK (
        memory_plugin_id IS NULL
        OR (
            typeof(memory_plugin_id) = 'text'
            AND length(CAST(memory_plugin_id AS BLOB)) BETWEEN 1 AND 255
            AND memory_plugin_id = trim(memory_plugin_id)
            AND instr(memory_plugin_id, char(0)) = 0
        )
    ),
    memory_recall_provider_id TEXT CHECK (
        memory_recall_provider_id IS NULL
        OR (
            typeof(memory_recall_provider_id) = 'text'
            AND length(CAST(memory_recall_provider_id AS BLOB)) BETWEEN 1 AND 255
            AND memory_recall_provider_id = trim(memory_recall_provider_id)
            AND instr(memory_recall_provider_id, char(0)) = 0
        )
    ),
    memory_observe_provider_id TEXT CHECK (
        memory_observe_provider_id IS NULL
        OR (
            typeof(memory_observe_provider_id) = 'text'
            AND length(CAST(memory_observe_provider_id AS BLOB)) BETWEEN 1 AND 255
            AND memory_observe_provider_id = trim(memory_observe_provider_id)
            AND instr(memory_observe_provider_id, char(0)) = 0
        )
    ),
    memory_scope_id TEXT CHECK (
        memory_scope_id IS NULL
        OR (
            typeof(memory_scope_id) = 'text'
            AND length(CAST(memory_scope_id AS BLOB)) BETWEEN 1 AND 255
            AND memory_scope_id = trim(memory_scope_id)
            AND instr(memory_scope_id, char(0)) = 0
        )
    ),
    computer_resource_reference TEXT CHECK (
        computer_resource_reference IS NULL
        OR (
            typeof(computer_resource_reference) = 'text'
            AND length(computer_resource_reference) = 36
            AND substr(computer_resource_reference, 9, 1) = '-'
            AND substr(computer_resource_reference, 14, 1) = '-'
            AND substr(computer_resource_reference, 19, 1) = '-'
            AND substr(computer_resource_reference, 24, 1) = '-'
            AND replace(computer_resource_reference, '-', '') NOT GLOB '*[^0123456789abcdef]*'
        )
    ),
    computer_selection_id TEXT CHECK (
        computer_selection_id IS NULL
        OR (
            typeof(computer_selection_id) = 'text'
            AND length(computer_selection_id) = 71
            AND substr(computer_selection_id, 1, 7) = 'sha256:'
            AND substr(computer_selection_id, 8) NOT GLOB '*[^0123456789abcdef]*'
        )
    ),
    image_generation_provider_id TEXT CHECK (
        image_generation_provider_id IS NULL
        OR (
            typeof(image_generation_provider_id) = 'text'
            AND length(CAST(image_generation_provider_id AS BLOB)) BETWEEN 1 AND 255
            AND image_generation_provider_id = trim(image_generation_provider_id)
            AND instr(image_generation_provider_id, char(0)) = 0
        )
    ),
    image_generation_provider_plugin_id TEXT CHECK (
        image_generation_provider_plugin_id IS NULL
        OR (
            typeof(image_generation_provider_plugin_id) = 'text'
            AND length(CAST(image_generation_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
            AND image_generation_provider_plugin_id = trim(image_generation_provider_plugin_id)
            AND instr(image_generation_provider_plugin_id, char(0)) = 0
        )
    ),
    image_generation_model_id TEXT CHECK (
        image_generation_model_id IS NULL
        OR (
            typeof(image_generation_model_id) = 'text'
            AND length(CAST(image_generation_model_id AS BLOB)) BETWEEN 1 AND 255
            AND image_generation_model_id = trim(image_generation_model_id)
            AND instr(image_generation_model_id, char(0)) = 0
        )
    ),
    web_search_provider_id TEXT CHECK (
        web_search_provider_id IS NULL
        OR (
            typeof(web_search_provider_id) = 'text'
            AND length(CAST(web_search_provider_id AS BLOB)) BETWEEN 1 AND 255
            AND web_search_provider_id = trim(web_search_provider_id)
            AND instr(web_search_provider_id, char(0)) = 0
        )
    ),
    web_search_provider_plugin_id TEXT CHECK (
        web_search_provider_plugin_id IS NULL
        OR (
            typeof(web_search_provider_plugin_id) = 'text'
            AND length(CAST(web_search_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
            AND web_search_provider_plugin_id = trim(web_search_provider_plugin_id)
            AND instr(web_search_provider_plugin_id, char(0)) = 0
        )
    ),
    web_search_model_id TEXT CHECK (
        web_search_model_id IS NULL
        OR (
            typeof(web_search_model_id) = 'text'
            AND length(CAST(web_search_model_id AS BLOB)) BETWEEN 1 AND 255
            AND web_search_model_id = trim(web_search_model_id)
            AND instr(web_search_model_id, char(0)) = 0
        )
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
    CHECK (
        (memory_mode = 'disabled'
            AND memory_plugin_id IS NULL
            AND memory_recall_provider_id IS NULL
            AND memory_observe_provider_id IS NULL
            AND memory_scope_id IS NULL)
        OR
        (memory_mode = 'bound'
            AND memory_plugin_id IS NOT NULL
            AND memory_recall_provider_id IS NOT NULL
            AND memory_observe_provider_id IS NOT NULL
            AND memory_scope_id IS NOT NULL)
    ),
    CHECK (
        (family IN (
                'agent.run.composition_preset.sequential_trusted_host.v1',
                'agent.run.composition_preset.sequential_trusted_host.v2',
                'agent.run.composition_preset.sequential_trusted_host.v3',
                'agent.run.composition_preset.sequential_trusted_host.v4'
            )
            AND computer_resource_reference IS NOT NULL
            AND computer_selection_id IS NULL)
        OR
        (family = 'agent.run.composition_preset.sequential_trusted_host.v5'
            AND computer_resource_reference IS NULL
            AND computer_selection_id IS NOT NULL)
    ),
    CHECK (
        (family = 'agent.run.composition_preset.sequential_trusted_host.v1'
            AND image_generation_provider_id IS NULL
            AND image_generation_provider_plugin_id IS NULL
            AND image_generation_model_id IS NULL
            AND web_search_provider_id IS NULL
            AND web_search_provider_plugin_id IS NULL
            AND web_search_model_id IS NULL)
        OR
        (family IN (
                'agent.run.composition_preset.sequential_trusted_host.v2',
                'agent.run.composition_preset.sequential_trusted_host.v3',
                'agent.run.composition_preset.sequential_trusted_host.v4',
                'agent.run.composition_preset.sequential_trusted_host.v5'
            )
            AND (
                (image_generation_provider_id IS NULL
                    AND image_generation_provider_plugin_id IS NULL
                    AND image_generation_model_id IS NULL)
                OR
                (image_generation_provider_id IS NOT NULL
                    AND image_generation_provider_plugin_id IS NOT NULL
                    AND image_generation_model_id IS NOT NULL)
            )
            AND (
                (web_search_provider_id IS NULL
                    AND web_search_provider_plugin_id IS NULL
                    AND web_search_model_id IS NULL)
                OR
                (web_search_provider_id IS NOT NULL
                    AND web_search_provider_plugin_id IS NOT NULL
                    AND web_search_model_id IS NOT NULL)
            ))
    ),
    CHECK (updated_at >= created_at),
    CHECK (
        (status = 'active' AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at IS NOT NULL AND deleted_at >= created_at)
    )
);

INSERT INTO agent_run_sequential_composition_presets_v0042 (
    preset_id,
    family,
    display_name,
    agent_provider_id,
    agent_provider_plugin_id,
    model_provider_id,
    model_provider_plugin_id,
    model_id,
    memory_mode,
    memory_plugin_id,
    memory_recall_provider_id,
    memory_observe_provider_id,
    memory_scope_id,
    computer_resource_reference,
    computer_selection_id,
    image_generation_provider_id,
    image_generation_provider_plugin_id,
    image_generation_model_id,
    web_search_provider_id,
    web_search_provider_plugin_id,
    web_search_model_id,
    revision,
    status,
    created_at,
    updated_at,
    deleted_at
)
SELECT
    preset_id,
    family,
    display_name,
    agent_provider_id,
    agent_provider_plugin_id,
    model_provider_id,
    model_provider_plugin_id,
    model_id,
    memory_mode,
    memory_plugin_id,
    memory_recall_provider_id,
    memory_observe_provider_id,
    memory_scope_id,
    computer_resource_reference,
    NULL,
    image_generation_provider_id,
    image_generation_provider_plugin_id,
    image_generation_model_id,
    web_search_provider_id,
    web_search_provider_plugin_id,
    web_search_model_id,
    revision,
    status,
    created_at,
    updated_at,
    deleted_at
FROM agent_run_sequential_composition_presets;

DROP TABLE agent_run_sequential_composition_presets;

ALTER TABLE agent_run_sequential_composition_presets_v0042
RENAME TO agent_run_sequential_composition_presets;

CREATE INDEX agent_run_sequential_composition_presets_status_updated_idx
ON agent_run_sequential_composition_presets (status, updated_at, preset_id);

CREATE TABLE agent_run_sequential_composition_preset_default (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    preset_id TEXT NOT NULL REFERENCES agent_run_sequential_composition_presets(preset_id),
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

INSERT INTO agent_run_sequential_composition_preset_default (
    singleton, preset_id, preset_revision, set_at
)
SELECT singleton, preset_id, preset_revision, set_at
FROM migration_0042_sequential_composition_preset_default;

DROP TABLE migration_0042_sequential_composition_preset_default;
