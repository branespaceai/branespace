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
