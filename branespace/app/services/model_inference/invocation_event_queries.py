from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.sqlite.events.store import read_event_results_by_types_after
from branespace.kernel.domain.events import require_non_empty
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)

_MODEL_INVOCATION_TERMINAL_EVENT_TYPES = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)


@dataclass(frozen=True)
class ModelInvocationTerminalEventResult:
    sequence: int
    event_id: str
    event_type: str
    terminal_state: str


def read_model_invocation_terminal_event_after(
    path: Path,
    *,
    invocation_id: str,
    after_sequence: int,
) -> ModelInvocationTerminalEventResult | None:
    normalized_invocation_id = require_non_empty("invocation_id", invocation_id)
    latest: ModelInvocationTerminalEventResult | None = None
    results = read_event_results_by_types_after(
        path,
        event_types=_MODEL_INVOCATION_TERMINAL_EVENT_TYPES,
        after_sequence=after_sequence,
        limit=50,
    )
    for result in results:
        event = result.event
        if event is None:
            continue
        if event.source != MODEL_INVOCATION_EVENT_SOURCE:
            continue
        try:
            payload = parse_model_invocation_terminal_payload(event.payload)
        except ModelInvocationValidationError:
            continue
        if payload["invocation_id"] != normalized_invocation_id:
            continue
        latest = ModelInvocationTerminalEventResult(
            sequence=result.sequence,
            event_id=result.event_id,
            event_type=result.event_type,
            terminal_state=payload["terminal_state"],
        )
    return latest
