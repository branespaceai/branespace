from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID, uuid4

from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OPERATION_SCHEMA_VERSION,
    MemoryObserveRequest,
)

__all__: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, repr=False, init=False)
class _SealedMemoryObserveEnvelope:
    """One volatile host-authored input identity for every Observe lane."""

    request: MemoryObserveRequest = field(repr=False)
    observation_id: str
    causal_exclusion_id: str

    def __init__(self) -> None:
        raise TypeError("Memory Observe envelopes must be sealed by the host.")

    def __post_init__(self) -> None:
        if (
            type(self.request) is not MemoryObserveRequest
            or not _is_canonical_uuid(self.observation_id)
            or not _is_canonical_uuid(self.causal_exclusion_id)
        ):
            raise ValueError("Memory Observe envelope unavailable.")
        MemoryObserveRequest.__post_init__(self.request)

    def __repr__(self) -> str:
        return "<sealed Memory Observe envelope>"


def _seal_memory_observe_envelope(
    *,
    text_inputs: tuple[str, ...],
    causal_exclusion_id: str,
) -> _SealedMemoryObserveEnvelope:
    """Seal input and causality once without persisting or hashing content."""

    if type(text_inputs) is not tuple or not _is_canonical_uuid(causal_exclusion_id):
        raise ValueError("Memory Observe envelope unavailable.")
    request = MemoryObserveRequest.from_payload(
        {
            "schema_version": MEMORY_OPERATION_SCHEMA_VERSION,
            "input": [{"type": "text", "text": text} for text in text_inputs],
        }
    )
    observation_id = str(uuid4())
    if not _is_canonical_uuid(observation_id):
        raise ValueError("Memory Observe envelope unavailable.")
    envelope = object.__new__(_SealedMemoryObserveEnvelope)
    object.__setattr__(envelope, "request", request)
    object.__setattr__(envelope, "observation_id", observation_id)
    object.__setattr__(envelope, "causal_exclusion_id", causal_exclusion_id)
    envelope.__post_init__()
    return envelope


def _is_canonical_uuid(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        return str(UUID(value)) == value
    except ValueError, AttributeError, TypeError:
        return False
