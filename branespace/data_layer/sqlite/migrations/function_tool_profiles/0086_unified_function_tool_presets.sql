-- ADR-159: admit the additive unified function-tool profile.
-- Preserve existing records, authority, current triggers and profile identities.

CREATE TABLE migration_0086_agent_run_sequential_composition_presets AS SELECT * FROM agent_run_sequential_composition_presets;

CREATE TABLE migration_0086_agent_run_sequential_composition_preset_default AS SELECT * FROM agent_run_sequential_composition_preset_default;

CREATE TABLE migration_0086_agent_run_function_tool_preset_bindings AS SELECT * FROM agent_run_function_tool_preset_bindings;

DELETE FROM agent_run_sequential_composition_preset_default;

DELETE FROM agent_run_function_tool_preset_bindings;

DROP TABLE agent_run_sequential_composition_presets;

CREATE TABLE "agent_run_sequential_composition_presets" (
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
        'agent.run.composition_preset.sequential_trusted_host.v5',
        'agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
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
    function_tool_binding_set_digest TEXT CHECK (
        function_tool_binding_set_digest IS NULL
        OR (typeof(function_tool_binding_set_digest) = 'text'
            AND length(function_tool_binding_set_digest) = 71
            AND substr(function_tool_binding_set_digest, 1, 7) = 'sha256:'
            AND substr(function_tool_binding_set_digest, 8) NOT GLOB '*[^0123456789abcdef]*')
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
    ), function_tool_execution_profile TEXT CHECK (
    function_tool_execution_profile IS NULL
    OR (
        family = 'agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
        AND function_tool_execution_profile IN (
            'agent.run.sequential.conversation_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4'
        )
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
        (family IN ('agent.run.composition_preset.sequential_trusted_host.v5', 'agent.run.composition_preset.sequential_function_tools_trusted_host.v1')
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
                'agent.run.composition_preset.sequential_trusted_host.v5',
                'agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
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
    CHECK (
        (family = 'agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
            AND function_tool_binding_set_digest IS NOT NULL)
        OR
        (family != 'agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
            AND function_tool_binding_set_digest IS NULL)
    ),
    UNIQUE (preset_id, revision, family),
    CHECK (updated_at >= created_at),
    CHECK (
        (status = 'active' AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at IS NOT NULL AND deleted_at >= created_at)
    )
);

INSERT INTO agent_run_sequential_composition_presets SELECT * FROM migration_0086_agent_run_sequential_composition_presets;

INSERT INTO agent_run_sequential_composition_preset_default SELECT * FROM migration_0086_agent_run_sequential_composition_preset_default;

INSERT INTO agent_run_function_tool_preset_bindings SELECT * FROM migration_0086_agent_run_function_tool_preset_bindings;

CREATE INDEX agent_run_sequential_composition_presets_status_updated_idx
ON agent_run_sequential_composition_presets (status, updated_at, preset_id);

DROP TABLE migration_0086_agent_run_sequential_composition_preset_default;

DROP TABLE migration_0086_agent_run_function_tool_preset_bindings;

DROP TABLE migration_0086_agent_run_sequential_composition_presets;
