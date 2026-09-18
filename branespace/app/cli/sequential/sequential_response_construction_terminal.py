"""Content-free terminalization helpers for the selected local CLI."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from branespace.app.cli.sequential.sequential_response_construction_output import (
    LocalCliSequentialResponseConstructionOutput,
    LocalCliSequentialResponseConstructionOutputReceipt,
    LocalCliSequentialResponseConstructionOutputState,
)
from branespace.app.cli.sequential.sequential_response_construction_sink import (
    LocalCliSequentialResponseConstructionCompletion,
    LocalCliSequentialResponseConstructionCompletionState,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AgentRunSequentialResponseConstructionSelection,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    canonical_agent_run_sequential_response_construction_command_result_bytes,
    revalidate_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareRequest,
    parse_sequential_run_prepare_request,
)

_INPUT_UNAVAILABLE = "selected v2 local CLI invocation input is unavailable."
_DISCLOSURE_WITHHELD_DIAGNOSTIC = "Sequential agent response disclosure was withheld."
_OUTCOME_UNKNOWN_DIAGNOSTIC = "Sequential agent response disclosure outcome is unknown."
_DISCLOSURE_FAILED_DIAGNOSTIC = "Sequential agent response disclosure failed."


def _emit_projected_result(
    *,
    result: AgentRunSequentialResponseConstructionCommandResult,
    output: LocalCliSequentialResponseConstructionOutput,
    diagnostic_stream: object,
) -> int:
    """Make one content-free projected-result handoff and classify its exit."""

    canonical: bytes | None = None
    exact: AgentRunSequentialResponseConstructionCommandResult | None = None
    failed = False
    try:
        if (
            type(result) is not AgentRunSequentialResponseConstructionCommandResult
            or type(output) is not LocalCliSequentialResponseConstructionOutput
        ):
            raise TypeError
        exact = revalidate_agent_run_sequential_response_construction_command_result(result)
        withheld = (
            exact.state
            is AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD
            and exact.disclosure_disposition is AgentRunSequentialDisclosureDisposition.WITHHELD
            and exact.disclosure is None
        )
        ordinary = (
            exact.state
            not in {
                AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
                AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
                AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_FAILED,
            }
            and exact.disclosure_disposition
            is AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE
            and exact.disclosure is None
        )
        if exact is not result or (not ordinary and not withheld):
            raise ValueError
        canonical = canonical_agent_run_sequential_response_construction_command_result_bytes(exact)
    except BaseException:
        failed = True
    result = None  # type: ignore[assignment]
    if failed or canonical is None or exact is None:
        canonical = None
        exact = None
        _write_diagnostic(diagnostic_stream, _DISCLOSURE_FAILED_DIAGNOSTIC)
        return 1

    receipt: LocalCliSequentialResponseConstructionOutputReceipt | None = None
    try:
        receipt = output.handoff(canonical)
    except BaseException:
        receipt = None
    canonical = None
    if (
        type(receipt) is not LocalCliSequentialResponseConstructionOutputReceipt
        or receipt.state is not LocalCliSequentialResponseConstructionOutputState.SUCCEEDED
    ):
        exact = None
        _write_diagnostic(diagnostic_stream, _DISCLOSURE_FAILED_DIAGNOSTIC)
        return 1
    if exact.state is AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD:
        _write_diagnostic(diagnostic_stream, _DISCLOSURE_WITHHELD_DIAGNOSTIC)
    elif exact.state is AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN:
        _write_diagnostic(diagnostic_stream, _OUTCOME_UNKNOWN_DIAGNOSTIC)
    exact = None
    return 1


def _complete_construction_output(
    completion: LocalCliSequentialResponseConstructionCompletion,
    *,
    diagnostic_stream: object,
) -> int:
    """Classify an operation-owned handoff without attempting another output."""

    if type(completion) is not LocalCliSequentialResponseConstructionCompletion:
        _write_diagnostic(diagnostic_stream, _DISCLOSURE_FAILED_DIAGNOSTIC)
        return 1
    if completion.state is LocalCliSequentialResponseConstructionCompletionState.RELEASED:
        return 0
    if completion.state is LocalCliSequentialResponseConstructionCompletionState.WITHHELD:
        _write_diagnostic(diagnostic_stream, _DISCLOSURE_WITHHELD_DIAGNOSTIC)
        return 1
    _write_diagnostic(diagnostic_stream, _DISCLOSURE_FAILED_DIAGNOSTIC)
    return 1


def _write_diagnostic(stream: object, message: str) -> None:
    """Make one best-effort fixed stderr write and a separate flush attempt."""

    if type(message) is not str or message not in {
        _DISCLOSURE_WITHHELD_DIAGNOSTIC,
        _OUTCOME_UNKNOWN_DIAGNOSTIC,
        _DISCLOSURE_FAILED_DIAGNOSTIC,
    }:
        return
    try:
        write = stream.write
        flush = stream.flush
    except BaseException:
        return
    if not callable(write) or not callable(flush):
        return
    try:
        write(message + "\n")
    except BaseException:
        return
    try:
        flush()
    except BaseException:
        return


def _validated_prepare_request(
    binder: Callable[[str], SequentialRunPrepareRequest],
    *,
    resource_reference: str,
) -> SequentialRunPrepareRequest:
    request: SequentialRunPrepareRequest | None = None
    snapshot: SequentialRunPrepareRequest | None = None
    failed = False
    try:
        if not callable(binder) or type(resource_reference) is not str:
            raise TypeError
        request = binder(resource_reference)
        if type(request) is not SequentialRunPrepareRequest:
            raise TypeError
        snapshot = parse_sequential_run_prepare_request(request.payload)
        if snapshot != request or snapshot.payload["resource_reference"] != resource_reference:
            raise ValueError
    except BaseException:
        failed = True
    binder = None  # type: ignore[assignment]
    resource_reference = None  # type: ignore[assignment]
    request = None
    if failed or snapshot is None:
        snapshot = None
        raise ValueError(_INPUT_UNAVAILABLE) from None
    return snapshot


def _memory_selectors(
    request: SequentialRunPrepareRequest,
) -> tuple[object, object, object] | None:
    if type(request) is not SequentialRunPrepareRequest:
        raise TypeError(_INPUT_UNAVAILABLE)
    payload = request.payload
    if payload["memory_mode"] == "disabled":
        return None
    if payload["memory_mode"] == "bound":
        return (
            payload["memory_recall_provider_id"],
            payload["memory_observe_provider_id"],
            payload["memory_scope_id"],
        )
    raise ValueError(_INPUT_UNAVAILABLE)


def _require_selection(
    value: AgentRunSequentialResponseConstructionSelection,
) -> AgentRunSequentialResponseConstructionSelection:
    snapshot: AgentRunSequentialResponseConstructionSelection | None = None
    failed = False
    try:
        if type(value) is not AgentRunSequentialResponseConstructionSelection:
            raise TypeError
        snapshot = AgentRunSequentialResponseConstructionSelection(value.payload)
        if snapshot != value:
            raise ValueError
    except BaseException:
        failed = True
    value = None  # type: ignore[assignment]
    if failed or snapshot is None:
        snapshot = None
        raise ValueError(_INPUT_UNAVAILABLE)
    return snapshot


def _canonical_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    exact: tuple[Path, ...] | None = None
    failed = False
    try:
        if isinstance(source_roots, str | bytes | Path):
            raise ValueError
        exact = tuple(Path(root).expanduser().resolve() for root in source_roots)
    except BaseException:
        failed = True
    source_roots = None  # type: ignore[assignment]
    if failed or exact is None:
        raise ValueError(_INPUT_UNAVAILABLE) from None
    return exact


def _best_effort_close(value: Any) -> None:
    if value is None:
        return
    try:
        close = value.close
    except BaseException:
        return
    if not callable(close):
        return
    try:
        close()
    except BaseException:
        return


__all__: tuple[str, ...] = ()
