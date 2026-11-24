from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDocument,
    AgentRunCompositionPresetValidationError,
    new_preset_id,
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
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetDeleted,
    AgentRunCompositionPresetError,
    AgentRunCompositionPresetNotFound,
    AgentRunCompositionPresetRevisionConflict,
    AgentRunCompositionPresetService,
)

from .dtos import (
    AgentRunCompositionPresetDefaultMutationResult,
    AgentRunCompositionPresetMutationResult,
)
from .queries import default_result, preset_result
from .storage import PRESET_STORAGE_ERRORS, preset_write_storage

CREATE_AGENT_RUN_COMPOSITION_PRESET_COMMAND = "kernel.agent_run.composition_presets.create"
REPLACE_AGENT_RUN_COMPOSITION_PRESET_COMMAND = "kernel.agent_run.composition_presets.replace"
DELETE_AGENT_RUN_COMPOSITION_PRESET_COMMAND = "kernel.agent_run.composition_presets.delete"
SET_DEFAULT_AGENT_RUN_COMPOSITION_PRESET_COMMAND = (
    "kernel.agent_run.composition_presets.default_set"
)
CLEAR_DEFAULT_AGENT_RUN_COMPOSITION_PRESET_COMMAND = (
    "kernel.agent_run.composition_presets.default_clear"
)

SET_PROFILE_REASONING_COMMAND = "kernel.agent_run.profiles.reasoning_effort.set"

_ALLOWED_ORIGINS = (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
AGENT_RUN_COMPOSITION_PRESET_COMMAND_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(name=name, allowed_origins=_ALLOWED_ORIGINS)
        for name in (
            CREATE_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
            REPLACE_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
            DELETE_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
            SET_DEFAULT_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
            CLEAR_DEFAULT_AGENT_RUN_COMPOSITION_PRESET_COMMAND,
            SET_PROFILE_REASONING_COMMAND,
        )
    )
)


class AgentRunCompositionPresetCommandError(RuntimeError):
    pass


class AgentRunCompositionPresetCommandConflict(AgentRunCompositionPresetCommandError):
    pass


class AgentRunCompositionPresetCommandUnavailable(AgentRunCompositionPresetCommandError):
    pass


class AgentRunCompositionPresetCommandOutcomeUnknown(AgentRunCompositionPresetCommandUnavailable):
    pass


def _utc_now() -> datetime:
    return datetime.now(UTC)


def create_agent_run_composition_preset(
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
    command_origin: str | None,
    actor_id: str | None = None,
    preset_id_factory: Callable[[], str] = new_preset_id,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> AgentRunCompositionPresetMutationResult:
    _require_command(CREATE_AGENT_RUN_COMPOSITION_PRESET_COMMAND, command_origin, actor_id)
    document = _document(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
    )
    preset_id = preset_id_factory()
    try:
        with _composition(home, storage_provider) as service:
            result = service.create(
                preset_id=preset_id,
                document=document,
                timestamp=_timestamp(clock),
                command_origin=command_origin,
                actor_id=actor_id,
            )
    except AgentRunCompositionPresetRevisionConflict as exc:
        raise AgentRunCompositionPresetCommandConflict(str(exc)) from exc
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunCompositionPresetCommandOutcomeUnknown(
            "composition preset outcome is unknown; refetch before another command."
        ) from exc
    except (AgentRunCompositionPresetError, AgentRunCompositionPresetValidationError) as exc:
        raise AgentRunCompositionPresetCommandError(str(exc)) from exc
    except PRESET_STORAGE_ERRORS as exc:
        raise AgentRunCompositionPresetCommandUnavailable(
            "composition preset service is unavailable."
        ) from exc
    return AgentRunCompositionPresetMutationResult(
        preset=preset_result(result.record),
        changed=result.changed,
    )


def replace_agent_run_composition_preset(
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
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> AgentRunCompositionPresetMutationResult:
    _require_command(REPLACE_AGENT_RUN_COMPOSITION_PRESET_COMMAND, command_origin, actor_id)
    document = _document(
        display_name=display_name,
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        model_provider_plugin_id=model_provider_plugin_id,
        model_id=model_id,
        compaction_provider_id=compaction_provider_id,
        compaction_provider_plugin_id=compaction_provider_plugin_id,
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


def delete_agent_run_composition_preset(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> AgentRunCompositionPresetMutationResult:
    _require_command(DELETE_AGENT_RUN_COMPOSITION_PRESET_COMMAND, command_origin, actor_id)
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


def set_default_agent_run_composition_preset(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> AgentRunCompositionPresetDefaultMutationResult:
    _require_command(SET_DEFAULT_AGENT_RUN_COMPOSITION_PRESET_COMMAND, command_origin, actor_id)
    try:
        with _composition(home, storage_provider) as service:
            result = service.set_default(
                preset_id=preset_id,
                expected_revision=expected_revision,
                timestamp=_timestamp(clock),
                command_origin=command_origin,
                actor_id=actor_id,
            )
    except AgentRunCompositionPresetRevisionConflict as exc:
        raise AgentRunCompositionPresetCommandConflict(str(exc)) from exc
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunCompositionPresetCommandOutcomeUnknown(
            "composition preset default outcome is unknown; refetch before another command."
        ) from exc
    except (
        AgentRunCompositionPresetDeleted,
        AgentRunCompositionPresetError,
        AgentRunCompositionPresetNotFound,
        AgentRunCompositionPresetValidationError,
    ) as exc:
        raise AgentRunCompositionPresetCommandError(str(exc)) from exc
    except PRESET_STORAGE_ERRORS as exc:
        raise AgentRunCompositionPresetCommandUnavailable(
            "composition preset service is unavailable."
        ) from exc
    return AgentRunCompositionPresetDefaultMutationResult(
        default=None if result.default is None else default_result(result.default),
        changed=result.changed,
    )


def clear_default_agent_run_composition_preset(
    *,
    home: Path | None,
    expected_preset_id: str | None,
    expected_preset_revision: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> AgentRunCompositionPresetDefaultMutationResult:
    _require_command(CLEAR_DEFAULT_AGENT_RUN_COMPOSITION_PRESET_COMMAND, command_origin, actor_id)
    try:
        with _composition(home, storage_provider) as service:
            result = service.clear_default(
                expected_preset_id=expected_preset_id,
                expected_preset_revision=expected_preset_revision,
                timestamp=_timestamp(clock),
                command_origin=command_origin,
                actor_id=actor_id,
            )
    except AgentRunCompositionPresetRevisionConflict as exc:
        raise AgentRunCompositionPresetCommandConflict(str(exc)) from exc
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunCompositionPresetCommandOutcomeUnknown(
            "composition preset default outcome is unknown; refetch before another command."
        ) from exc
    except (AgentRunCompositionPresetError, AgentRunCompositionPresetValidationError) as exc:
        raise AgentRunCompositionPresetCommandError(str(exc)) from exc
    except PRESET_STORAGE_ERRORS as exc:
        raise AgentRunCompositionPresetCommandUnavailable(
            "composition preset service is unavailable."
        ) from exc
    return AgentRunCompositionPresetDefaultMutationResult(
        default=None if result.default is None else default_result(result.default),
        changed=result.changed,
    )


def _mutation(
    *,
    home: Path | None,
    operation,
    storage_provider=None,
) -> AgentRunCompositionPresetMutationResult:
    try:
        with _composition(home, storage_provider) as service:
            result = operation(service)
    except AgentRunCompositionPresetRevisionConflict as exc:
        raise AgentRunCompositionPresetCommandConflict(str(exc)) from exc
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunCompositionPresetCommandOutcomeUnknown(
            "composition preset outcome is unknown; refetch before another command."
        ) from exc
    except (
        AgentRunCompositionPresetDeleted,
        AgentRunCompositionPresetError,
        AgentRunCompositionPresetNotFound,
        AgentRunCompositionPresetValidationError,
    ) as exc:
        raise AgentRunCompositionPresetCommandError(str(exc)) from exc
    except PRESET_STORAGE_ERRORS as exc:
        raise AgentRunCompositionPresetCommandUnavailable(
            "composition preset service is unavailable."
        ) from exc
    return AgentRunCompositionPresetMutationResult(
        preset=preset_result(result.record),
        changed=result.changed,
    )


def _document(**values: str) -> AgentRunCompositionPresetDocument:
    try:
        return AgentRunCompositionPresetDocument(**values)
    except AgentRunCompositionPresetValidationError as exc:
        raise AgentRunCompositionPresetCommandError(str(exc)) from exc


def _require_command(command_name: str, command_origin: str | None, actor_id: str | None) -> None:
    try:
        AGENT_RUN_COMPOSITION_PRESET_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise AgentRunCompositionPresetCommandError(str(exc)) from exc


@contextmanager
def _composition(home, storage_provider):
    with (
        preset_write_storage(home, storage_provider) as storage,
        storage.provider.session() as session,
    ):
        yield AgentRunCompositionPresetService(
            presets=session.presets,
            events=session.events,
            transactions=storage.transactions(session),
        )


def _timestamp(clock: Callable[[], datetime]) -> str:
    value = clock()
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise AgentRunCompositionPresetCommandError("clock must return an aware datetime.")
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
