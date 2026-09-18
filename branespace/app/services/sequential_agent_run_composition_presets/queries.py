from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.sequential_agent_run_composition_presets import (
    SequentialAgentRunCompositionPresetReadError,
    read_sequential_agent_run_composition_preset,
    read_sequential_agent_run_composition_preset_default,
    read_sequential_agent_run_composition_presets,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    SequentialAgentRunCompositionPresetDocumentV2,
    SequentialAgentRunCompositionPresetDocumentV3,
    SequentialAgentRunCompositionPresetDocumentV4,
    SequentialAgentRunCompositionPresetDocumentV5,
    SequentialAgentRunCompositionPresetRecord,
    SequentialAgentRunFunctionToolPresetDocument,
    sequential_preset_execution_profile,
    sequential_preset_family,
)

from .dtos import (
    SequentialAgentRunCompositionPresetAnyResult,
    SequentialAgentRunCompositionPresetDefaultResult,
    SequentialAgentRunCompositionPresetListResult,
    SequentialAgentRunCompositionPresetResult,
    SequentialAgentRunCompositionPresetResultV2,
    SequentialAgentRunCompositionPresetResultV5,
    SequentialAgentRunFunctionToolPresetResult,
)


class SequentialAgentRunCompositionPresetQueryError(RuntimeError):
    pass


class SequentialAgentRunCompositionPresetQueryNotFound(
    SequentialAgentRunCompositionPresetQueryError
):
    pass


def get_sequential_agent_run_composition_preset(
    *,
    home: Path | None,
    preset_id: str,
) -> SequentialAgentRunCompositionPresetAnyResult:
    path = database_path(resolve_home(home))
    if not path.is_file():
        raise SequentialAgentRunCompositionPresetQueryError(
            "Branespace home is not initialized; run `branespace init` first."
        )
    try:
        record = read_sequential_agent_run_composition_preset(
            path,
            preset_id=preset_id,
        )
    except (SequentialAgentRunCompositionPresetReadError, ValueError) as exc:
        raise SequentialAgentRunCompositionPresetQueryError(
            "sequential composition preset registry is unavailable."
        ) from exc
    if record is None:
        raise SequentialAgentRunCompositionPresetQueryNotFound(
            "sequential composition preset was not found."
        )
    return preset_result(record)


def list_sequential_agent_run_composition_presets(
    *,
    home: Path | None,
    limit: int = 50,
    after_preset_id: str | None = None,
) -> SequentialAgentRunCompositionPresetListResult:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise SequentialAgentRunCompositionPresetQueryError("limit must be between 1 and 100.")
    path = database_path(resolve_home(home))
    if not path.is_file():
        raise SequentialAgentRunCompositionPresetQueryError(
            "Branespace home is not initialized; run `branespace init` first."
        )
    try:
        records = read_sequential_agent_run_composition_presets(
            path,
            limit=limit + 1,
            after_preset_id=after_preset_id,
        )
        default = read_sequential_agent_run_composition_preset_default(path)
    except (SequentialAgentRunCompositionPresetReadError, ValueError) as exc:
        raise SequentialAgentRunCompositionPresetQueryError(
            "sequential composition preset registry is unavailable."
        ) from exc
    has_more = len(records) > limit
    page = records[:limit]
    return SequentialAgentRunCompositionPresetListResult(
        family=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY,
        execution_profile=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE,
        limit=limit,
        returned_count=len(page),
        next_after_preset_id=page[-1].preset_id if has_more and page else None,
        default=None if default is None else default_result(default),
        presets=tuple(preset_result(record) for record in page),
    )


def preset_result(
    record: SequentialAgentRunCompositionPresetRecord,
) -> SequentialAgentRunCompositionPresetAnyResult:
    document = record.document
    common = dict(
        family=sequential_preset_family(document),
        execution_profile=sequential_preset_execution_profile(document),
        preset_id=record.preset_id,
        display_name=document.display_name,
        agent_provider_id=document.agent_provider_id,
        agent_provider_plugin_id=document.agent_provider_plugin_id,
        model_provider_id=document.model_provider_id,
        model_provider_plugin_id=document.model_provider_plugin_id,
        model_id=document.model_id,
        memory_mode=document.memory_mode.value,
        memory_plugin_id=document.memory_plugin_id,
        memory_recall_provider_id=document.memory_recall_provider_id,
        memory_observe_provider_id=document.memory_observe_provider_id,
        memory_scope_id=document.memory_scope_id,
        revision=record.revision,
        status=record.status.value,
        created_at=record.created_at,
        updated_at=record.updated_at,
        deleted_at=record.deleted_at,
    )
    if type(document) in {
        SequentialAgentRunCompositionPresetDocumentV5,
        SequentialAgentRunFunctionToolPresetDocument,
    }:
        function_tools = type(document) is SequentialAgentRunFunctionToolPresetDocument
        constructor = (
            SequentialAgentRunFunctionToolPresetResult
            if function_tools
            else SequentialAgentRunCompositionPresetResultV5
        )
        return constructor(
            **common,
            computer_selection_id=document.computer_selection_id.value,
            image_generation_provider_id=document.image_generation_provider_id,
            image_generation_provider_plugin_id=(document.image_generation_provider_plugin_id),
            image_generation_model_id=document.image_generation_model_id,
            web_search_provider_id=document.web_search_provider_id,
            web_search_provider_plugin_id=document.web_search_provider_plugin_id,
            web_search_model_id=document.web_search_model_id,
            **(
                {
                    "function_tool_bindings": tuple(
                        item.payload for item in document.function_tool_bindings.bindings
                    ),
                    "function_tool_binding_set_digest": document.function_tool_bindings.digest,
                }
                if function_tools
                else {}
            ),
        )
    common["computer_resource_reference"] = document.computer_resource_reference
    if type(document) in {
        SequentialAgentRunCompositionPresetDocumentV2,
        SequentialAgentRunCompositionPresetDocumentV3,
        SequentialAgentRunCompositionPresetDocumentV4,
    }:
        return SequentialAgentRunCompositionPresetResultV2(
            **common,
            image_generation_provider_id=document.image_generation_provider_id,
            image_generation_provider_plugin_id=(document.image_generation_provider_plugin_id),
            image_generation_model_id=document.image_generation_model_id,
            web_search_provider_id=document.web_search_provider_id,
            web_search_provider_plugin_id=document.web_search_provider_plugin_id,
            web_search_model_id=document.web_search_model_id,
        )
    return SequentialAgentRunCompositionPresetResult(**common)


def default_result(
    default: AgentRunCompositionPresetDefault,
) -> SequentialAgentRunCompositionPresetDefaultResult:
    return SequentialAgentRunCompositionPresetDefaultResult(
        preset_id=default.preset_id,
        preset_revision=default.preset_revision,
        set_at=default.set_at,
    )
