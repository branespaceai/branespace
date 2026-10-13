"""Preset command errors, typed document values and exact timestamps."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetDocument,
    SequentialAgentRunCompositionPresetDocumentV3,
    SequentialAgentRunCompositionPresetDocumentV4,
    SequentialAgentRunCompositionPresetDocumentV5,
    SequentialAgentRunCompositionPresetValidationError,
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied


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


def _timestamp(clock: Callable[[], datetime]) -> str:
    value = clock()
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise SequentialAgentRunCompositionPresetCommandError(
            "clock must return an aware datetime."
        )
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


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
