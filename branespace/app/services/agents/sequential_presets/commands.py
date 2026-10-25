from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from branespace.app.services.agents.sequential_presets.command_values import (
    SequentialAgentRunCompositionPresetCommandConflict,
    SequentialAgentRunCompositionPresetCommandError,
    SequentialAgentRunCompositionPresetCommandOutcomeUnknown,
    SequentialAgentRunCompositionPresetCommandUnavailable,
    _document,
    _document_v3,
    _document_v4,
    _document_v5,
    _timestamp,
)
from branespace.kernel.domain.agents.presets.composition_presets import new_preset_id
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetAnyDocument,
    SequentialAgentRunCompositionPresetValidationError,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetDeleted,
    SequentialAgentRunCompositionPresetError,
    SequentialAgentRunCompositionPresetNotFound,
    SequentialAgentRunCompositionPresetRevisionConflict,
)

from .command_values import (
    CLEAR_DEFAULT_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
    CREATE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
    DELETE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
    REPLACE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
    SET_DEFAULT_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
    _require_command,
)
from .command_values import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND_POLICY as SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND_POLICY,
)
from .dtos import (
    SequentialAgentRunCompositionPresetDefaultMutationResult,
    SequentialAgentRunCompositionPresetMutationResult,
)
from .managed_standard_identity import standard_sequential_preset_id
from .queries import default_result, preset_result
from .storage import SEQUENTIAL_PRESET_STORAGE_ERRORS
from .storage import composition as _composition


def _utc_now() -> datetime:
    return datetime.now(UTC)


def create_sequential_agent_run_composition_preset(
    *,
    home: Path | None,
    display_name: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
    compaction_provider_id: str | None = None,
    compaction_provider_plugin_id: str | None = None,
    memory_mode: str,
    memory_plugin_id: str | None,
    memory_recall_provider_id: str | None,
    memory_observe_provider_id: str | None,
    memory_scope_id: str | None,
    computer_resource_reference: str,
    command_origin: str | None,
    actor_id: str | None = None,
    preset_id_factory: Callable[[], str] = new_preset_id,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        CREATE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    document = _document(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_resource_reference=computer_resource_reference,
    )
    return _create_document(
        home=home,
        storage_provider=storage_provider,
        document=document,
        command_origin=command_origin,
        actor_id=actor_id,
        preset_id_factory=preset_id_factory,
        clock=clock,
    )


def create_sequential_agent_run_composition_preset_v3(
    *,
    home: Path | None,
    display_name: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
    compaction_provider_id: str | None = None,
    compaction_provider_plugin_id: str | None = None,
    memory_mode: str,
    memory_plugin_id: str | None,
    memory_recall_provider_id: str | None,
    memory_observe_provider_id: str | None,
    memory_scope_id: str | None,
    computer_resource_reference: str,
    image_generation_provider_id: str | None,
    image_generation_provider_plugin_id: str | None,
    image_generation_model_id: str | None,
    web_search_provider_id: str | None,
    web_search_provider_plugin_id: str | None,
    web_search_model_id: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    preset_id_factory: Callable[[], str] = new_preset_id,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        CREATE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    document = _document_v3(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_resource_reference=computer_resource_reference,
        image_generation_provider_id=image_generation_provider_id,
        image_generation_provider_plugin_id=image_generation_provider_plugin_id,
        image_generation_model_id=image_generation_model_id,
        web_search_provider_id=web_search_provider_id,
        web_search_provider_plugin_id=web_search_provider_plugin_id,
        web_search_model_id=web_search_model_id,
    )
    return _create_document(
        home=home,
        storage_provider=storage_provider,
        document=document,
        command_origin=command_origin,
        actor_id=actor_id,
        preset_id_factory=preset_id_factory,
        clock=clock,
    )


def create_sequential_agent_run_composition_preset_v4(
    *,
    home: Path | None,
    display_name: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
    compaction_provider_id: str | None = None,
    compaction_provider_plugin_id: str | None = None,
    memory_mode: str,
    memory_plugin_id: str | None,
    memory_recall_provider_id: str | None,
    memory_observe_provider_id: str | None,
    memory_scope_id: str | None,
    computer_resource_reference: str,
    image_generation_provider_id: str | None,
    image_generation_provider_plugin_id: str | None,
    image_generation_model_id: str | None,
    web_search_provider_id: str | None,
    web_search_provider_plugin_id: str | None,
    web_search_model_id: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    preset_id_factory: Callable[[], str] = new_preset_id,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        CREATE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    document = _document_v4(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_resource_reference=computer_resource_reference,
        image_generation_provider_id=image_generation_provider_id,
        image_generation_provider_plugin_id=image_generation_provider_plugin_id,
        image_generation_model_id=image_generation_model_id,
        web_search_provider_id=web_search_provider_id,
        web_search_provider_plugin_id=web_search_provider_plugin_id,
        web_search_model_id=web_search_model_id,
    )
    return _create_document(
        home=home,
        storage_provider=storage_provider,
        document=document,
        command_origin=command_origin,
        actor_id=actor_id,
        preset_id_factory=preset_id_factory,
        clock=clock,
    )


def create_sequential_agent_run_composition_preset_v5(
    *,
    home: Path | None,
    display_name: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
    compaction_provider_id: str | None = None,
    compaction_provider_plugin_id: str | None = None,
    memory_mode: str,
    memory_plugin_id: str | None,
    memory_recall_provider_id: str | None,
    memory_observe_provider_id: str | None,
    memory_scope_id: str | None,
    computer_selection_id: ComputerSelectionId,
    image_generation_provider_id: str | None,
    image_generation_provider_plugin_id: str | None,
    image_generation_model_id: str | None,
    web_search_provider_id: str | None,
    web_search_provider_plugin_id: str | None,
    web_search_model_id: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    preset_id_factory: Callable[[], str] = new_preset_id,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        CREATE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    document = _document_v5(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_selection_id=computer_selection_id,
        image_generation_provider_id=image_generation_provider_id,
        image_generation_provider_plugin_id=image_generation_provider_plugin_id,
        image_generation_model_id=image_generation_model_id,
        web_search_provider_id=web_search_provider_id,
        web_search_provider_plugin_id=web_search_provider_plugin_id,
        web_search_model_id=web_search_model_id,
    )
    return _create_document(
        home=home,
        storage_provider=storage_provider,
        document=document,
        command_origin=command_origin,
        actor_id=actor_id,
        preset_id_factory=preset_id_factory,
        clock=clock,
    )


def replace_sequential_agent_run_composition_preset(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    display_name: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
    compaction_provider_id: str | None = None,
    compaction_provider_plugin_id: str | None = None,
    memory_mode: str,
    memory_plugin_id: str | None,
    memory_recall_provider_id: str | None,
    memory_observe_provider_id: str | None,
    memory_scope_id: str | None,
    computer_resource_reference: str,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        REPLACE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    document = _document(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_resource_reference=computer_resource_reference,
    )
    return _mutation(
        home=home,
        storage_provider=storage_provider,
        operation=lambda service: service.replace(
            preset_id=preset_id,
            expected_revision=expected_revision,
            document=document,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        ),
    )


def replace_sequential_agent_run_composition_preset_v3(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    display_name: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
    compaction_provider_id: str | None = None,
    compaction_provider_plugin_id: str | None = None,
    memory_mode: str,
    memory_plugin_id: str | None,
    memory_recall_provider_id: str | None,
    memory_observe_provider_id: str | None,
    memory_scope_id: str | None,
    computer_resource_reference: str,
    image_generation_provider_id: str | None,
    image_generation_provider_plugin_id: str | None,
    image_generation_model_id: str | None,
    web_search_provider_id: str | None,
    web_search_provider_plugin_id: str | None,
    web_search_model_id: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        REPLACE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    document = _document_v3(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_resource_reference=computer_resource_reference,
        image_generation_provider_id=image_generation_provider_id,
        image_generation_provider_plugin_id=image_generation_provider_plugin_id,
        image_generation_model_id=image_generation_model_id,
        web_search_provider_id=web_search_provider_id,
        web_search_provider_plugin_id=web_search_provider_plugin_id,
        web_search_model_id=web_search_model_id,
    )
    return _mutation(
        home=home,
        storage_provider=storage_provider,
        operation=lambda service: service.replace(
            preset_id=preset_id,
            expected_revision=expected_revision,
            document=document,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        ),
    )


def replace_sequential_agent_run_composition_preset_v4(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    display_name: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
    compaction_provider_id: str | None = None,
    compaction_provider_plugin_id: str | None = None,
    memory_mode: str,
    memory_plugin_id: str | None,
    memory_recall_provider_id: str | None,
    memory_observe_provider_id: str | None,
    memory_scope_id: str | None,
    computer_resource_reference: str,
    image_generation_provider_id: str | None,
    image_generation_provider_plugin_id: str | None,
    image_generation_model_id: str | None,
    web_search_provider_id: str | None,
    web_search_provider_plugin_id: str | None,
    web_search_model_id: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        REPLACE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    document = _document_v4(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_resource_reference=computer_resource_reference,
        image_generation_provider_id=image_generation_provider_id,
        image_generation_provider_plugin_id=image_generation_provider_plugin_id,
        image_generation_model_id=image_generation_model_id,
        web_search_provider_id=web_search_provider_id,
        web_search_provider_plugin_id=web_search_provider_plugin_id,
        web_search_model_id=web_search_model_id,
    )
    return _mutation(
        home=home,
        storage_provider=storage_provider,
        operation=lambda service: service.replace(
            preset_id=preset_id,
            expected_revision=expected_revision,
            document=document,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        ),
    )


def replace_sequential_agent_run_composition_preset_v5(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    display_name: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
    compaction_provider_id: str | None = None,
    compaction_provider_plugin_id: str | None = None,
    memory_mode: str,
    memory_plugin_id: str | None,
    memory_recall_provider_id: str | None,
    memory_observe_provider_id: str | None,
    memory_scope_id: str | None,
    computer_selection_id: ComputerSelectionId,
    image_generation_provider_id: str | None,
    image_generation_provider_plugin_id: str | None,
    image_generation_model_id: str | None,
    web_search_provider_id: str | None,
    web_search_provider_plugin_id: str | None,
    web_search_model_id: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        REPLACE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    document = _document_v5(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_selection_id=computer_selection_id,
        image_generation_provider_id=image_generation_provider_id,
        image_generation_provider_plugin_id=image_generation_provider_plugin_id,
        image_generation_model_id=image_generation_model_id,
        web_search_provider_id=web_search_provider_id,
        web_search_provider_plugin_id=web_search_provider_plugin_id,
        web_search_model_id=web_search_model_id,
    )
    return _mutation(
        home=home,
        storage_provider=storage_provider,
        operation=lambda service: service.replace(
            preset_id=preset_id,
            expected_revision=expected_revision,
            document=document,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        ),
    )


def replace_sequential_agent_run_composition_preset_family_v3(
    *,
    home: Path | None,
    preset_id: str,
    inference_preset_id: str,
    expected_revision: str,
    display_name: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
    compaction_provider_id: str | None = None,
    compaction_provider_plugin_id: str | None = None,
    memory_mode: str,
    memory_plugin_id: str | None,
    memory_recall_provider_id: str | None,
    memory_observe_provider_id: str | None,
    memory_scope_id: str | None,
    computer_resource_reference: str,
    image_generation_provider_id: str | None,
    image_generation_provider_plugin_id: str | None,
    image_generation_model_id: str | None,
    web_search_provider_id: str | None,
    web_search_provider_plugin_id: str | None,
    web_search_model_id: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        REPLACE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    if preset_id != standard_sequential_preset_id(inference_preset_id):
        raise SequentialAgentRunCompositionPresetCommandConflict(
            "only the deterministic managed standard preset may change family."
        )
    document = _document_v3(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_resource_reference=computer_resource_reference,
        image_generation_provider_id=image_generation_provider_id,
        image_generation_provider_plugin_id=image_generation_provider_plugin_id,
        image_generation_model_id=image_generation_model_id,
        web_search_provider_id=web_search_provider_id,
        web_search_provider_plugin_id=web_search_provider_plugin_id,
        web_search_model_id=web_search_model_id,
    )
    return _mutation(
        home=home,
        storage_provider=storage_provider,
        operation=lambda service: service.replace_family(
            preset_id=preset_id,
            expected_revision=expected_revision,
            document=document,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        ),
    )


def replace_sequential_agent_run_composition_preset_family_v4(
    *,
    home: Path | None,
    preset_id: str,
    inference_preset_id: str,
    expected_revision: str,
    display_name: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
    compaction_provider_id: str | None = None,
    compaction_provider_plugin_id: str | None = None,
    memory_mode: str,
    memory_plugin_id: str | None,
    memory_recall_provider_id: str | None,
    memory_observe_provider_id: str | None,
    memory_scope_id: str | None,
    computer_resource_reference: str,
    image_generation_provider_id: str | None,
    image_generation_provider_plugin_id: str | None,
    image_generation_model_id: str | None,
    web_search_provider_id: str | None,
    web_search_provider_plugin_id: str | None,
    web_search_model_id: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        REPLACE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    if preset_id != standard_sequential_preset_id(inference_preset_id):
        raise SequentialAgentRunCompositionPresetCommandConflict(
            "only the deterministic managed standard preset may change family."
        )
    document = _document_v4(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_resource_reference=computer_resource_reference,
        image_generation_provider_id=image_generation_provider_id,
        image_generation_provider_plugin_id=image_generation_provider_plugin_id,
        image_generation_model_id=image_generation_model_id,
        web_search_provider_id=web_search_provider_id,
        web_search_provider_plugin_id=web_search_provider_plugin_id,
        web_search_model_id=web_search_model_id,
    )
    return _mutation(
        home=home,
        storage_provider=storage_provider,
        operation=lambda service: service.replace_family(
            preset_id=preset_id,
            expected_revision=expected_revision,
            document=document,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        ),
    )


def replace_sequential_agent_run_composition_preset_family_v5(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    display_name: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
    compaction_provider_id: str | None = None,
    compaction_provider_plugin_id: str | None = None,
    memory_mode: str,
    memory_plugin_id: str | None,
    memory_recall_provider_id: str | None,
    memory_observe_provider_id: str | None,
    memory_scope_id: str | None,
    computer_selection_id: ComputerSelectionId,
    image_generation_provider_id: str | None,
    image_generation_provider_plugin_id: str | None,
    image_generation_model_id: str | None,
    web_search_provider_id: str | None,
    web_search_provider_plugin_id: str | None,
    web_search_model_id: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        REPLACE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    document = _document_v5(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_selection_id=computer_selection_id,
        image_generation_provider_id=image_generation_provider_id,
        image_generation_provider_plugin_id=image_generation_provider_plugin_id,
        image_generation_model_id=image_generation_model_id,
        web_search_provider_id=web_search_provider_id,
        web_search_provider_plugin_id=web_search_provider_plugin_id,
        web_search_model_id=web_search_model_id,
    )
    return _mutation(
        home=home,
        storage_provider=storage_provider,
        operation=lambda service: service.replace_family(
            preset_id=preset_id,
            expected_revision=expected_revision,
            document=document,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        ),
    )


def delete_sequential_agent_run_composition_preset(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        DELETE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    return _mutation(
        home=home,
        storage_provider=storage_provider,
        operation=lambda service: service.delete(
            preset_id=preset_id,
            expected_revision=expected_revision,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        ),
    )


def set_default_sequential_agent_run_composition_preset(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetDefaultMutationResult:
    _require_command(
        SET_DEFAULT_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    try:
        with _composition(home, storage_provider, include_function_tools=True) as service:
            result = service.set_default(
                preset_id=preset_id,
                expected_revision=expected_revision,
                timestamp=_timestamp(clock),
                command_origin=command_origin,
                actor_id=actor_id,
            )
    except SequentialAgentRunCompositionPresetRevisionConflict as exc:
        raise SequentialAgentRunCompositionPresetCommandConflict(str(exc)) from exc
    except TransactionOutcomeUnknownError as exc:
        raise SequentialAgentRunCompositionPresetCommandOutcomeUnknown(
            "sequential preset default outcome is unknown; refetch before another command."
        ) from exc
    except (
        SequentialAgentRunCompositionPresetDeleted,
        SequentialAgentRunCompositionPresetError,
        SequentialAgentRunCompositionPresetNotFound,
        SequentialAgentRunCompositionPresetValidationError,
    ) as exc:
        raise SequentialAgentRunCompositionPresetCommandError(str(exc)) from exc
    except SEQUENTIAL_PRESET_STORAGE_ERRORS as exc:
        raise SequentialAgentRunCompositionPresetCommandUnavailable(
            "sequential composition preset service is unavailable."
        ) from exc
    return SequentialAgentRunCompositionPresetDefaultMutationResult(
        default=None if result.default is None else default_result(result.default),
        changed=result.changed,
    )


def clear_default_sequential_agent_run_composition_preset(
    *,
    home: Path | None,
    expected_preset_id: str | None,
    expected_preset_revision: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetDefaultMutationResult:
    _require_command(
        CLEAR_DEFAULT_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    try:
        with _composition(home, storage_provider, include_function_tools=True) as service:
            result = service.clear_default(
                expected_preset_id=expected_preset_id,
                expected_preset_revision=expected_preset_revision,
                timestamp=_timestamp(clock),
                command_origin=command_origin,
                actor_id=actor_id,
            )
    except SequentialAgentRunCompositionPresetRevisionConflict as exc:
        raise SequentialAgentRunCompositionPresetCommandConflict(str(exc)) from exc
    except TransactionOutcomeUnknownError as exc:
        raise SequentialAgentRunCompositionPresetCommandOutcomeUnknown(
            "sequential preset default outcome is unknown; refetch before another command."
        ) from exc
    except (
        SequentialAgentRunCompositionPresetError,
        SequentialAgentRunCompositionPresetValidationError,
    ) as exc:
        raise SequentialAgentRunCompositionPresetCommandError(str(exc)) from exc
    except SEQUENTIAL_PRESET_STORAGE_ERRORS as exc:
        raise SequentialAgentRunCompositionPresetCommandUnavailable(
            "sequential composition preset service is unavailable."
        ) from exc
    return SequentialAgentRunCompositionPresetDefaultMutationResult(
        default=None if result.default is None else default_result(result.default),
        changed=result.changed,
    )


def _mutation(*, home: Path | None, operation, storage_provider=None):
    try:
        with _composition(home, storage_provider) as service:
            result = operation(service)
    except SequentialAgentRunCompositionPresetRevisionConflict as exc:
        raise SequentialAgentRunCompositionPresetCommandConflict(str(exc)) from exc
    except TransactionOutcomeUnknownError as exc:
        raise SequentialAgentRunCompositionPresetCommandOutcomeUnknown(
            "sequential preset outcome is unknown; refetch before another command."
        ) from exc
    except (
        SequentialAgentRunCompositionPresetDeleted,
        SequentialAgentRunCompositionPresetError,
        SequentialAgentRunCompositionPresetNotFound,
        SequentialAgentRunCompositionPresetValidationError,
    ) as exc:
        raise SequentialAgentRunCompositionPresetCommandError(str(exc)) from exc
    except SEQUENTIAL_PRESET_STORAGE_ERRORS as exc:
        raise SequentialAgentRunCompositionPresetCommandUnavailable(
            "sequential composition preset service is unavailable."
        ) from exc
    return _mutation_result(result)


def _create_document(
    *,
    home: Path | None,
    document: SequentialAgentRunCompositionPresetAnyDocument,
    command_origin: str,
    actor_id: str | None,
    preset_id_factory: Callable[[], str],
    clock: Callable[[], datetime],
    storage_provider=None,
) -> SequentialAgentRunCompositionPresetMutationResult:
    return _mutation(
        home=home,
        storage_provider=storage_provider,
        operation=lambda service: service.create(
            preset_id=preset_id_factory(),
            document=document,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        ),
    )


def _mutation_result(result) -> SequentialAgentRunCompositionPresetMutationResult:
    return SequentialAgentRunCompositionPresetMutationResult(
        preset=preset_result(result.record),
        changed=result.changed,
    )
