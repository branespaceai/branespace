from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.conversation_agent_turns.store import (
    SQLiteAgentSessionTurnStore,
)
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.sequential_agent_run_composition_presets import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.presets.composition_presets import new_preset_id
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetAnyDocument,
    SequentialAgentRunCompositionPresetDocument,
    SequentialAgentRunCompositionPresetDocumentV3,
    SequentialAgentRunCompositionPresetDocumentV4,
    SequentialAgentRunCompositionPresetDocumentV5,
    SequentialAgentRunCompositionPresetValidationError,
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetDeleted,
    SequentialAgentRunCompositionPresetError,
    SequentialAgentRunCompositionPresetNotFound,
    SequentialAgentRunCompositionPresetRevisionConflict,
    SequentialAgentRunCompositionPresetService,
)

from .dtos import (
    SequentialAgentRunCompositionPresetDefaultMutationResult,
    SequentialAgentRunCompositionPresetMutationResult,
)
from .managed_standard_identity import standard_sequential_preset_id
from .queries import default_result, preset_result

CREATE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND = (
    "kernel.agent_run.sequential_composition_presets.create"
)
REPLACE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND = (
    "kernel.agent_run.sequential_composition_presets.replace"
)
DELETE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND = (
    "kernel.agent_run.sequential_composition_presets.delete"
)
SET_DEFAULT_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND = (
    "kernel.agent_run.sequential_composition_presets.default_set"
)
CLEAR_DEFAULT_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND = (
    "kernel.agent_run.sequential_composition_presets.default_clear"
)

_ALLOWED_ORIGINS = (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(name=name, allowed_origins=_ALLOWED_ORIGINS)
        for name in (
            CREATE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
            REPLACE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
            DELETE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
            SET_DEFAULT_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
            CLEAR_DEFAULT_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        )
    )
)


class SequentialAgentRunCompositionPresetCommandError(RuntimeError):
    pass


class SequentialAgentRunCompositionPresetCommandConflict(
    SequentialAgentRunCompositionPresetCommandError
):
    pass


class SequentialAgentRunCompositionPresetCommandUnavailable(
    SequentialAgentRunCompositionPresetCommandError
):
    pass


class SequentialAgentRunCompositionPresetCommandOutcomeUnknown(
    SequentialAgentRunCompositionPresetCommandUnavailable
):
    pass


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
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_resource_reference=computer_resource_reference,
    )
    return _create_document(
        home=home,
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
    memory_mode: str,
    memory_plugin_id: str | None,
    memory_recall_provider_id: str | None,
    memory_observe_provider_id: str | None,
    memory_scope_id: str | None,
    computer_resource_reference: str,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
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
        memory_mode=memory_mode,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
        computer_resource_reference=computer_resource_reference,
    )
    return _mutation(
        home=home,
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
) -> SequentialAgentRunCompositionPresetMutationResult:
    _require_command(
        DELETE_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    return _mutation(
        home=home,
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
) -> SequentialAgentRunCompositionPresetDefaultMutationResult:
    _require_command(
        SET_DEFAULT_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    try:
        with _composition(home, include_function_tools=True) as service:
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
    except DATABASE_OPERATION_ERRORS as exc:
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
) -> SequentialAgentRunCompositionPresetDefaultMutationResult:
    _require_command(
        CLEAR_DEFAULT_SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    try:
        with _composition(home, include_function_tools=True) as service:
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
    except DATABASE_OPERATION_ERRORS as exc:
        raise SequentialAgentRunCompositionPresetCommandUnavailable(
            "sequential composition preset service is unavailable."
        ) from exc
    return SequentialAgentRunCompositionPresetDefaultMutationResult(
        default=None if result.default is None else default_result(result.default),
        changed=result.changed,
    )


def _mutation(*, home: Path | None, operation):
    try:
        with _composition(home) as service:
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
    except DATABASE_OPERATION_ERRORS as exc:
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
) -> SequentialAgentRunCompositionPresetMutationResult:
    try:
        with _composition(home) as service:
            result = service.create(
                preset_id=preset_id_factory(),
                document=document,
                timestamp=_timestamp(clock),
                command_origin=command_origin,
                actor_id=actor_id,
            )
    except SequentialAgentRunCompositionPresetRevisionConflict as exc:
        raise SequentialAgentRunCompositionPresetCommandConflict(str(exc)) from exc
    return _mutation_result(result)


def _mutation_result(result) -> SequentialAgentRunCompositionPresetMutationResult:
    return SequentialAgentRunCompositionPresetMutationResult(
        preset=preset_result(result.record),
        changed=result.changed,
    )


def _document(**values: object) -> SequentialAgentRunCompositionPresetDocument:
    try:
        normalized = dict(values)
        normalized["memory_mode"] = SequentialAgentRunMemoryMode(values["memory_mode"])
        return SequentialAgentRunCompositionPresetDocument(**normalized)
    except (SequentialAgentRunCompositionPresetValidationError, ValueError) as exc:
        raise SequentialAgentRunCompositionPresetCommandError(str(exc)) from exc


def _document_v3(**values: object) -> SequentialAgentRunCompositionPresetDocumentV3:
    try:
        normalized = dict(values)
        normalized["memory_mode"] = SequentialAgentRunMemoryMode(values["memory_mode"])
        return SequentialAgentRunCompositionPresetDocumentV3(**normalized)
    except (SequentialAgentRunCompositionPresetValidationError, ValueError) as exc:
        raise SequentialAgentRunCompositionPresetCommandError(str(exc)) from exc


def _document_v4(**values: object) -> SequentialAgentRunCompositionPresetDocumentV4:
    try:
        normalized = dict(values)
        normalized["memory_mode"] = SequentialAgentRunMemoryMode(values["memory_mode"])
        return SequentialAgentRunCompositionPresetDocumentV4(**normalized)
    except (SequentialAgentRunCompositionPresetValidationError, ValueError) as exc:
        raise SequentialAgentRunCompositionPresetCommandError(str(exc)) from exc


def _document_v5(**values: object) -> SequentialAgentRunCompositionPresetDocumentV5:
    try:
        normalized = dict(values)
        normalized["memory_mode"] = SequentialAgentRunMemoryMode(values["memory_mode"])
        return SequentialAgentRunCompositionPresetDocumentV5(**normalized)
    except (SequentialAgentRunCompositionPresetValidationError, ValueError) as exc:
        raise SequentialAgentRunCompositionPresetCommandError(str(exc)) from exc


def _require_command(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise SequentialAgentRunCompositionPresetCommandError(str(exc)) from exc


class _composition:
    def __init__(self, home: Path | None, *, include_function_tools: bool = False) -> None:
        self._include_function_tools = include_function_tools
        path = database_path(resolve_home(home))
        if not path.is_file():
            raise SequentialAgentRunCompositionPresetCommandUnavailable(
                "Branespace home is not initialized; run `branespace init` first."
            )
        self._connection = connect_database(path)

    def __enter__(self) -> SequentialAgentRunCompositionPresetService:
        connection = self._connection
        return SequentialAgentRunCompositionPresetService(
            presets=SQLiteSequentialAgentRunCompositionPresetStore(
                connection, legacy_only=not self._include_function_tools
            ),
            revision_use=SQLiteAgentSessionTurnStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )

    def __exit__(self, *_args: object) -> None:
        self._connection.close()


def _timestamp(clock: Callable[[], datetime]) -> str:
    value = clock()
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise SequentialAgentRunCompositionPresetCommandError(
            "clock must return an aware datetime."
        )
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
