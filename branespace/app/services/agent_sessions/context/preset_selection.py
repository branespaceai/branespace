"""Exact current preset selection for newly accepted Session turns."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.app.services.agent_sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionUnavailable,
)
from branespace.app.services.agent_sessions.lifecycle.command_support import _SESSION_READ_ERRORS
from branespace.data_layer.sqlite.agent_run_composition_presets.store import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.sequential_agent_run_composition_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    sequential_preset_family,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnSelection,
)


def _selection_from_record(record, *, model_id: str | None) -> AgentSessionTurnSelection:
    document = record.document
    selected_model = document.model_id if model_id is None else model_id
    return AgentSessionTurnSelection(
        preset_id=record.preset_id,
        preset_revision=record.revision,
        preset_display_name=document.display_name,
        agent_provider_id=document.agent_provider_id,
        agent_provider_plugin_id=document.agent_provider_plugin_id,
        model_provider_id=document.model_provider_id,
        model_provider_plugin_id=document.model_provider_plugin_id,
        model_id=selected_model,
    )


def _conversation_authority_selection_for_sequential_turn(
    *,
    model_only_selection: AgentSessionTurnSelection,
    sequential_selection: AgentSessionTurnSelection,
) -> AgentSessionTurnSelection:
    if (
        model_only_selection.agent_provider_plugin_id
        != sequential_selection.agent_provider_plugin_id
    ):
        raise AgentSessionConflict(
            "sequential and companion Agent providers must share one Agent plugin."
        )
    return AgentSessionTurnSelection(
        preset_id=model_only_selection.preset_id,
        preset_revision=model_only_selection.preset_revision,
        preset_display_name=model_only_selection.preset_display_name,
        agent_provider_id=model_only_selection.agent_provider_id,
        agent_provider_plugin_id=model_only_selection.agent_provider_plugin_id,
        model_provider_id=sequential_selection.model_provider_id,
        model_provider_plugin_id=sequential_selection.model_provider_plugin_id,
        model_id=sequential_selection.model_id,
    )


def _selection_from_current_preset(
    *, app_home: Path, preset_id: str, preset_revision: str, model_id: str | None
) -> AgentSessionTurnSelection:
    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            record = SQLiteAgentRunCompositionPresetStore(connection).get(preset_id)
    except _SESSION_READ_ERRORS as exc:
        raise AgentSessionUnavailable("selected run profile could not be read.") from exc
    if (
        record is None
        or record.status is not AgentRunCompositionPresetStatus.ACTIVE
        or record.revision != preset_revision
    ):
        raise AgentSessionConflict("selected run profile is not current and active.")
    return _selection_from_record(record, model_id=model_id)


def _selection_from_current_sequential_preset(
    *, app_home: Path, preset_id: str, preset_revision: str, model_id: str | None
) -> tuple[AgentSessionTurnSelection, str]:
    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            record = SQLiteSequentialAgentRunCompositionPresetStore(connection).get(preset_id)
    except _SESSION_READ_ERRORS as exc:
        raise AgentSessionUnavailable("selected sequential run profile could not be read.") from exc
    if (
        record is None
        or record.status is not AgentRunCompositionPresetStatus.ACTIVE
        or record.revision != preset_revision
    ):
        raise AgentSessionConflict("selected sequential run profile is not current and active.")
    family = sequential_preset_family(record.document)
    if family == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4:
        raise AgentSessionConflict(
            "selected sequential run profile's computer selection needs updating."
        )
    if family != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5:
        raise AgentSessionConflict(
            "selected sequential run profile is retained for inspection only."
        )
    return _selection_from_record(record, model_id=model_id), family
