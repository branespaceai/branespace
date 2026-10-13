"""Canonical facts for private managed pending intent, never dispatch authority."""

from dataclasses import dataclass
from uuid import UUID, uuid5

from branespace.kernel.domain.agents.sessions.pending_inputs import (
    TRANSITIONS,
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import NodeAuthorityScope

CAPTURE_EVENT = "kernel.conversation_inputs.origin.captured"
CONTROL_EVENT = "kernel.conversation_inputs.control.updated"
CAPTURE_RELATION = "core.conversation.pending_input.origin"


def require_uuid(value):
    try:
        valid = type(value) is str and str(UUID(value)) == value
    except ValueError, AttributeError:
        valid = False
    if not valid:
        raise PendingInputConflict("Managed queue identity is invalid.")


def _provenance(event_id, sequence, *, absent=False):
    if absent and event_id is None and sequence is None:
        return
    require_uuid(event_id)
    if type(sequence) is not int or sequence < 1:
        raise PendingInputConflict("Managed queue provenance is invalid.")


def input_relation_id(input_id, role):
    return str(uuid5(UUID(input_id), role))


@dataclass(frozen=True, slots=True)
class PendingInputFact:
    record: PendingInput
    event_id: str
    event_sequence: int

    def __post_init__(self):
        if type(self.record) is not PendingInput:
            raise PendingInputConflict("Managed queue record is invalid.")
        _provenance(self.event_id, self.event_sequence)


@dataclass(frozen=True, slots=True)
class ManagedPendingInputCapture:
    input_id: str
    session_id: str
    authority_scope: NodeAuthorityScope
    node_id: str
    enrollment_event_id: str
    source_event_id: str | None = None
    source_event_sequence: int | None = None

    def __post_init__(self):
        for value in (self.input_id, self.session_id, self.node_id, self.enrollment_event_id):
            require_uuid(value)
        if type(self.authority_scope) is not NodeAuthorityScope:
            raise PendingInputConflict("Managed queue scope is invalid.")
        _provenance(self.source_event_id, self.source_event_sequence, absent=True)

    def payload(self):
        return {
            "input_id": self.input_id,
            "session_id": self.session_id,
            **self.authority_scope.payload(),
            "node_id": self.node_id,
            "enrollment_event_id": self.enrollment_event_id,
        }

    @classmethod
    def from_payload(cls, payload, *, event_id, event_sequence):
        try:
            value = cls(
                input_id=payload["input_id"],
                session_id=payload["session_id"],
                authority_scope=NodeAuthorityScope(
                    payload["store_id"],
                    payload["history_id"],
                    payload["context_id"],
                    PrincipalScope(payload["principal_id"], payload["private_space_id"]),
                ),
                node_id=payload["node_id"],
                enrollment_event_id=payload["enrollment_event_id"],
                source_event_id=event_id,
                source_event_sequence=event_sequence,
            )
            if value.payload() != dict(payload):
                raise ValueError
            return value
        except ValueError, TypeError, KeyError:
            raise PendingInputConflict("Managed queue origin is invalid.") from None


@dataclass(frozen=True, slots=True)
class PendingInputControl:
    session_id: str
    revision: int = 0
    paused: bool = True
    reviewed_turn_id: str | None = None
    source_event_id: str | None = None
    source_event_sequence: int | None = None
    history_id: str | None = None

    def __post_init__(self):
        require_uuid(self.session_id)
        if self.history_id is not None:
            require_uuid(self.history_id)
        if type(self.revision) is not int or self.revision < 0 or type(self.paused) is not bool:
            raise PendingInputConflict("Managed queue control is invalid.")
        if self.reviewed_turn_id is not None:
            require_uuid(self.reviewed_turn_id)
        if self.revision == 0:
            if (
                not self.paused
                or self.reviewed_turn_id is not None
                or (self.source_event_id is not None or self.source_event_sequence is not None)
            ):
                raise PendingInputConflict("Uninitialized managed queues are paused.")
        else:
            _provenance(self.source_event_id, self.source_event_sequence)

    def payload(self):
        return {
            "session_id": self.session_id,
            "revision": self.revision,
            "paused": self.paused,
            "reviewed_turn_id": self.reviewed_turn_id,
            **({"history_id": self.history_id} if self.history_id is not None else {}),
        }


def require_initial_input(record, capture):
    require_managed_input_record(record)
    if type(record) is not PendingInput or type(capture) is not ManagedPendingInputCapture:
        raise PendingInputConflict("Managed queue input is invalid.")
    if (
        record.input_id != capture.input_id
        or record.session_id != capture.session_id
        or record.mode != "queue"
        or record.state != "pending"
        or record.revision != 1
        or record.target_turn_id is not None
        or record.turn_id is not None
        or record.reason is not None
        or capture.source_event_id is not None
    ):
        raise PendingInputConflict("Managed queue creation is invalid.")


def require_input_change(record, previous):
    """Permit only queue edits and the existing one-shot state transitions."""
    require_managed_input_record(record)
    require_managed_input_record(previous)
    if type(record) is not PendingInput or type(previous) is not PendingInput:
        raise PendingInputConflict("Managed queue update is invalid.")
    if (
        any(
            getattr(record, key) != getattr(previous, key)
            for key in ("input_id", "session_id", "mode", "request_digest", "target_turn_id")
        )
        or record.mode != "queue"
        or record.revision != previous.revision + 1
    ):
        raise PendingInputConflict("Managed queue identity or revision changed.")
    if record.state not in TRANSITIONS[previous.state] or record.state == "applied":
        raise PendingInputConflict("Managed queue transition is invalid.")
    if (previous.state != "pending" or record.state != "pending") and (
        record.command_object_id,
        record.position,
    ) != (previous.command_object_id, previous.position):
        raise PendingInputConflict("Started queue input cannot be edited.")
    if record.turn_id != previous.turn_id and not (
        previous.state == "dispatching"
        and record.state == "running"
        and previous.turn_id is None
        and record.turn_id is not None
    ):
        raise PendingInputConflict("Managed queue turn binding changed.")


def require_managed_input_record(record):
    if type(record) is not PendingInput or (
        record.mode != "queue"
        or record.target_turn_id is not None
        or record.state == "applied"
        or (record.state in {"pending", "dispatching"} and record.turn_id is not None)
        or (record.state in {"running", "completed"} and record.turn_id is None)
    ):
        raise PendingInputConflict("Managed queue record is invalid.")
    if record.reason is not None and (
        type(record.reason) is not str
        or not record.reason
        or len(record.reason) > 128
        or any(ord(character) < 32 for character in record.reason)
    ):
        raise PendingInputConflict("Managed queue reason is invalid.")
