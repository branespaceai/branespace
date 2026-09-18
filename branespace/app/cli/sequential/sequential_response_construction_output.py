"""One-attempt binary CLI handoff for an already-built ADR-125 result.

This port is only a process-local, secondary at-most-once fence around stdout.
It grants no authority and is not a durable release claim.  The operation-owned
sink must call :meth:`LocalCliSequentialResponseConstructionOutput.handoff`
inside the sink's atomic current-authority and destination-bound claim boundary.
"""

from __future__ import annotations

import io
import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Never

from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_COMMAND_RESULT_BYTES,
)

_INPUT_INVALID = "Sequential response construction CLI output is invalid."
_STREAM_INELIGIBLE = "Sequential response construction CLI output stream is ineligible."
_HANDOFF_CONSUMED = "Sequential response construction CLI output handoff is consumed."
_PROCESS_LOCAL = "Sequential response construction CLI output is process-local."


class LocalCliSequentialResponseConstructionOutputState(StrEnum):
    """Closed, content-free result of the sole binary stdout attempt."""

    SUCCEEDED = "succeeded"
    SHORT_WRITE = "short_write"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class LocalCliSequentialResponseConstructionOutputReceipt:
    """Content-free classification of one claimed stdout handoff."""

    state: LocalCliSequentialResponseConstructionOutputState

    def __post_init__(self) -> None:
        if type(self.state) is not LocalCliSequentialResponseConstructionOutputState:
            raise TypeError("Sequential response construction CLI output receipt is invalid.")

    def __repr__(self) -> str:
        return f"<LocalCliSequentialResponseConstructionOutputReceipt state={self.state.value!r}>"


_OUTCOME_UNKNOWN_RECEIPT = LocalCliSequentialResponseConstructionOutputReceipt(
    state=LocalCliSequentialResponseConstructionOutputState.OUTCOME_UNKNOWN
)


class LocalCliSequentialResponseConstructionOutput:
    """Permit at most one exact, LF-terminated binary stdout handoff.

    The caller supplies complete, already-validated canonical selected-v2 result
    bytes without a trailing LF.  This class deliberately does not parse,
    serialize, truncate, retry, replace, or confer release authority.
    """

    __slots__ = ("_consumed", "_lock", "_stream")

    def __init__(self, stream: object) -> None:
        _eligible_binary_stream_methods(stream)
        self._stream = stream
        self._lock = threading.Lock()
        self._consumed = False

    def handoff(
        self,
        canonical_result_bytes: bytes,
    ) -> LocalCliSequentialResponseConstructionOutputReceipt:
        """Claim and make the sole allowed binary write/flush attempt."""

        framed_result = _validated_framed_result(canonical_result_bytes)
        with self._lock:
            if self._consumed:
                raise RuntimeError(_HANDOFF_CONSUMED)
            write, flush = _eligible_binary_stream_methods(self._stream)
            try:
                self._consumed = True
                written = write(framed_result)
                flush()
                if type(written) is int and 0 <= written < len(framed_result):
                    receipt = _receipt(
                        LocalCliSequentialResponseConstructionOutputState.SHORT_WRITE
                    )
                    return (
                        receipt
                        if type(receipt) is LocalCliSequentialResponseConstructionOutputReceipt
                        else _OUTCOME_UNKNOWN_RECEIPT
                    )
                if type(written) is int and written == len(framed_result):
                    receipt = _receipt(LocalCliSequentialResponseConstructionOutputState.SUCCEEDED)
                    return (
                        receipt
                        if type(receipt) is LocalCliSequentialResponseConstructionOutputReceipt
                        else _OUTCOME_UNKNOWN_RECEIPT
                    )
                return _OUTCOME_UNKNOWN_RECEIPT
            except BaseException:
                return _OUTCOME_UNKNOWN_RECEIPT

    def __repr__(self) -> str:
        return "<LocalCliSequentialResponseConstructionOutput>"

    def __copy__(self) -> Never:
        raise TypeError(_PROCESS_LOCAL)

    def __deepcopy__(self, memo: object) -> Never:
        del memo
        raise TypeError(_PROCESS_LOCAL)

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError(_PROCESS_LOCAL)


def _validated_framed_result(canonical_result_bytes: object) -> bytes:
    if type(canonical_result_bytes) is not bytes:
        raise TypeError(_INPUT_INVALID)
    if (
        len(canonical_result_bytes)
        > AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_COMMAND_RESULT_BYTES
        or canonical_result_bytes.endswith(b"\n")
    ):
        raise ValueError(_INPUT_INVALID)
    return canonical_result_bytes + b"\n"


def _eligible_binary_stream_methods(
    stream: object,
) -> tuple[Callable[[bytes], object], Callable[[], object]]:
    type_check_failed = False
    try:
        eligible_type = isinstance(stream, (io.RawIOBase, io.BufferedIOBase))
    except BaseException:
        type_check_failed = True
        eligible_type = False
    if type_check_failed or not eligible_type:
        raise TypeError(_STREAM_INELIGIBLE)
    method_check_failed = False
    try:
        closed = stream.closed
        writable = stream.writable()
        write = stream.write
        flush = stream.flush
    except BaseException:
        method_check_failed = True
        closed = True
        writable = False
        write = None
        flush = None
    if method_check_failed or (
        type(closed) is not bool
        or closed
        or type(writable) is not bool
        or not writable
        or not callable(write)
        or not callable(flush)
    ):
        raise TypeError(_STREAM_INELIGIBLE)
    return write, flush


def _receipt(
    state: LocalCliSequentialResponseConstructionOutputState,
) -> LocalCliSequentialResponseConstructionOutputReceipt:
    return LocalCliSequentialResponseConstructionOutputReceipt(state=state)
