from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agent_run_composition_presets import (
    AgentRunCompositionPresetReadError,
    read_agent_run_composition_preset,
    read_agent_run_composition_preset_default,
    read_agent_run_composition_presets,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE,
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetRecord,
)

from .dtos import (
    AgentRunCompositionPresetDefaultResult,
    AgentRunCompositionPresetListResult,
    AgentRunCompositionPresetResult,
)


class AgentRunCompositionPresetQueryError(RuntimeError):
    pass


class AgentRunCompositionPresetQueryNotFound(AgentRunCompositionPresetQueryError):
    pass


def get_agent_run_composition_preset(
    *,
    home: Path | None,
    preset_id: str,
) -> AgentRunCompositionPresetResult:
    path = database_path(resolve_home(home))
    if not path.is_file():
        raise AgentRunCompositionPresetQueryError(
            "Branespace home is not initialized; run `branespace init` first."
        )
    try:
        record = read_agent_run_composition_preset(path, preset_id=preset_id)
    except (AgentRunCompositionPresetReadError, ValueError) as exc:
        raise AgentRunCompositionPresetQueryError(
            "composition preset registry is unavailable."
        ) from exc
    if record is None:
        raise AgentRunCompositionPresetQueryNotFound(
            "composition preset was not found."
        )
    return preset_result(record)


def list_agent_run_composition_presets(
    *,
    home: Path | None,
    limit: int = 50,
    after_preset_id: str | None = None,
) -> AgentRunCompositionPresetListResult:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise AgentRunCompositionPresetQueryError("limit must be between 1 and 100.")
    path = database_path(resolve_home(home))
    if not path.is_file():
        raise AgentRunCompositionPresetQueryError(
            "Branespace home is not initialized; run `branespace init` first."
        )
    try:
        records = read_agent_run_composition_presets(
            path,
            limit=limit + 1,
            after_preset_id=after_preset_id,
        )
        default = read_agent_run_composition_preset_default(path)
    except (AgentRunCompositionPresetReadError, ValueError) as exc:
        raise AgentRunCompositionPresetQueryError(
            "composition preset registry is unavailable."
        ) from exc
    has_more = len(records) > limit
    page = records[:limit]
    return AgentRunCompositionPresetListResult(
        family=AGENT_RUN_COMPOSITION_PRESET_FAMILY,
        execution_profile=AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE,
        limit=limit,
        returned_count=len(page),
        next_after_preset_id=page[-1].preset_id if has_more and page else None,
        default=None if default is None else default_result(default),
        presets=tuple(preset_result(record) for record in page),
    )


def preset_result(record: AgentRunCompositionPresetRecord) -> AgentRunCompositionPresetResult:
    document = record.document
    return AgentRunCompositionPresetResult(
        family=AGENT_RUN_COMPOSITION_PRESET_FAMILY,
        execution_profile=AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE,
        preset_id=record.preset_id,
        display_name=document.display_name,
        agent_provider_id=document.agent_provider_id,
        agent_provider_plugin_id=document.agent_provider_plugin_id,
        model_provider_id=document.model_provider_id,
        model_provider_plugin_id=document.model_provider_plugin_id,
        model_id=document.model_id,
        revision=record.revision,
        status=record.status.value,
        created_at=record.created_at,
        updated_at=record.updated_at,
        deleted_at=record.deleted_at,
    )


def default_result(
    default: AgentRunCompositionPresetDefault,
) -> AgentRunCompositionPresetDefaultResult:
    return AgentRunCompositionPresetDefaultResult(
        preset_id=default.preset_id,
        preset_revision=default.preset_revision,
        set_at=default.set_at,
    )
