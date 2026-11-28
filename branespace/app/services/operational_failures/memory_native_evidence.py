"""Match native rebuild journal events to their owner and form failure evidence."""

from __future__ import annotations

from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.operational_failures import FailureEvidence
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
)
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorStep

_NATIVE_LAYOUT_EVENT_SOURCE = "kernel.storage.native_vector_layout"
_NATIVE_LAYOUT_ACTOR_ID = "local.node.operator"
_NATIVE_LAYOUT_ENTERED_EVENT_TYPE = "kernel.storage.native_vector_layout.entered.v1"
_NATIVE_LAYOUT_SETTLED_EVENT_TYPE = "kernel.storage.native_vector_layout.settled.v1"


def _native_event_matches(
    *,
    event: Event | None,
    job_id: str,
    authorization_digest: str,
    step: MemoryNativeVectorStep,
    phase: str,
    expected_history_payload: dict | None = None,
) -> bool:
    if type(event) is not Event:
        return False
    expected_type = (
        _NATIVE_LAYOUT_ENTERED_EVENT_TYPE
        if phase == "entered"
        else _NATIVE_LAYOUT_SETTLED_EVENT_TYPE
    )
    payload = event.payload
    if (
        event.source != _NATIVE_LAYOUT_EVENT_SOURCE
        or event.actor_id != _NATIVE_LAYOUT_ACTOR_ID
        or event.event_type != expected_type
        or payload.get("job_id") != job_id
        or payload.get("authorization_digest") != authorization_digest
        or payload.get("step") != step
    ):
        return False
    if expected_history_payload is not None and "history" in payload:
        return payload.get("history") == expected_history_payload
    return True


def _native_step_evidence(
    *,
    record: MemoryRevectorizeJobAuthorizationRecord,
    event: Event,
) -> tuple[FailureEvidence, ...]:
    return (
        FailureEvidence(
            RelationTargetType.JOB,
            record.job_id,
            record.authorization_digest,
        ),
        FailureEvidence(
            RelationTargetType.EVENT,
            event.id,
            str(event.sequence),
        ),
    )
