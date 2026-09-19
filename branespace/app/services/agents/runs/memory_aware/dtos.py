from __future__ import annotations

import re
from dataclasses import dataclass, field

from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryOperationProfileValidationError,
    validate_memory_operation_profile_id,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_MAX_ITEM_COUNT,
    MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS,
)

MEMORY_AWARE_AGENT_RUN_PROFILE_PLAN_SCHEMA_VERSION = 1
_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_MAX_IDENTIFIER_UTF8_BYTES = 255
_RECALL_SLOT_STATES = frozenset(("contributed", "valid_empty", "optional_failed"))
_RECALL_FANOUT_STATES = frozenset(
    ("succeeded", "failed", "authority_denied", "unavailable", "outcome_unknown")
)
_OPAQUE_REFERENCE_SERIALIZATION_REASON = "Opaque agent-run reference is not serializable."


@dataclass(frozen=True, slots=True)
class AgentRunMemoryAwareOperationBindingContext:
    schema_version: int
    execution_profile: str
    binding_digest: str

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("schema_version is unsupported.")
        if (
            type(self.execution_profile) is not str
            or self.execution_profile != AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
        ):
            raise ValueError("execution_profile is unsupported.")
        if (
            type(self.binding_digest) is not str
            or _DIGEST_PATTERN.fullmatch(self.binding_digest) is None
        ):
            raise ValueError("binding_digest must be a sha256 digest.")


class _OpaqueIdentityReference:
    __slots__ = ()

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"

    def __copy__(self) -> _OpaqueIdentityReference:
        return type(self)()

    def __deepcopy__(self, _memo: dict[int, object]) -> _OpaqueIdentityReference:
        return type(self)()

    def __reduce_ex__(self, _protocol: int) -> object:
        raise TypeError(_OPAQUE_REFERENCE_SERIALIZATION_REASON)


class AgentRunFrozenBaseBlockReference(_OpaqueIdentityReference):
    """Identity-only reference to one host-snapshotted provider base block."""

    __slots__ = ()


class AgentRunMemoryItemHandle(_OpaqueIdentityReference):
    """Identity-only handle to one recalled Memory item in this live operation."""

    __slots__ = ()


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunMemoryRecallSlot:
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    participant_required: bool
    slot_state: str
    item_count: int

    def __post_init__(self) -> None:
        if not _valid_identity(self.provider_id) or not _valid_identity(self.provider_plugin_id):
            raise ValueError("Memory recall slot unavailable.")
        if type(self.participant_ordinal) is not int or self.participant_ordinal < 0:
            raise ValueError("Memory recall slot unavailable.")
        if type(self.participant_required) is not bool:
            raise ValueError("Memory recall slot unavailable.")
        if type(self.slot_state) is not str or self.slot_state not in _RECALL_SLOT_STATES:
            raise ValueError("Memory recall slot unavailable.")
        if (
            type(self.item_count) is not int
            or self.item_count < 0
            or self.item_count > MEMORY_RECALL_MAX_ITEM_COUNT
        ):
            raise ValueError("Memory recall slot unavailable.")
        if self.slot_state == "contributed" and self.item_count < 1:
            raise ValueError("Memory recall slot unavailable.")
        if self.slot_state != "contributed" and self.item_count != 0:
            raise ValueError("Memory recall slot unavailable.")
        if self.slot_state == "optional_failed" and self.participant_required:
            raise ValueError("Memory recall slot unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunMemoryRecallItem:
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    item_ordinal: int
    text: str = field(repr=False)
    handle: AgentRunMemoryItemHandle = field(repr=False)

    def __post_init__(self) -> None:
        if not _valid_identity(self.provider_id) or not _valid_identity(self.provider_plugin_id):
            raise ValueError("Memory recall item unavailable.")
        if type(self.participant_ordinal) is not int or self.participant_ordinal < 0:
            raise ValueError("Memory recall item unavailable.")
        if type(self.item_ordinal) is not int or self.item_ordinal < 0:
            raise ValueError("Memory recall item unavailable.")
        if not _valid_text(self.text):
            raise ValueError("Memory recall item unavailable.")
        if type(self.handle) is not AgentRunMemoryItemHandle:
            raise ValueError("Memory recall item unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunMemoryRecallResult:
    slots: tuple[AgentRunMemoryRecallSlot, ...]
    items: tuple[AgentRunMemoryRecallItem, ...] = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.slots) is not tuple or any(
            type(slot) is not AgentRunMemoryRecallSlot for slot in self.slots
        ):
            raise ValueError("Memory recall result unavailable.")
        if type(self.items) is not tuple or any(
            type(item) is not AgentRunMemoryRecallItem for item in self.items
        ):
            raise ValueError("Memory recall result unavailable.")
        if not _recall_items_match_slots(self.slots, self.items):
            raise ValueError("Memory recall result unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryRecallHostSlot:
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    participant_required: bool
    slot_state: str
    item_count: int

    def __post_init__(self) -> None:
        AgentRunMemoryRecallSlot(
            provider_id=self.provider_id,
            provider_plugin_id=self.provider_plugin_id,
            participant_ordinal=self.participant_ordinal,
            participant_required=self.participant_required,
            slot_state=self.slot_state,
            item_count=self.item_count,
        )


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryRecallHostItem:
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    item_ordinal: int
    text: str = field(repr=False)

    def __post_init__(self) -> None:
        if not _valid_identity(self.provider_id) or not _valid_identity(self.provider_plugin_id):
            raise ValueError("Memory recall host item unavailable.")
        if type(self.participant_ordinal) is not int or self.participant_ordinal < 0:
            raise ValueError("Memory recall host item unavailable.")
        if type(self.item_ordinal) is not int or self.item_ordinal < 0:
            raise ValueError("Memory recall host item unavailable.")
        if not _valid_text(self.text):
            raise ValueError("Memory recall host item unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryRecallHostResult:
    fanout_state: str
    slots: tuple[_AgentRunMemoryRecallHostSlot, ...]
    items: tuple[_AgentRunMemoryRecallHostItem, ...] = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.fanout_state) is not str or self.fanout_state not in _RECALL_FANOUT_STATES:
            raise ValueError("Memory recall host result unavailable.")
        if type(self.slots) is not tuple or any(
            type(slot) is not _AgentRunMemoryRecallHostSlot for slot in self.slots
        ):
            raise ValueError("Memory recall host result unavailable.")
        if type(self.items) is not tuple or any(
            type(item) is not _AgentRunMemoryRecallHostItem for item in self.items
        ):
            raise ValueError("Memory recall host result unavailable.")
        if self.fanout_state != "succeeded" and (self.slots or self.items):
            raise ValueError("Memory recall host result unavailable.")
        if len(self.slots) > AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS:
            raise ValueError("Memory recall host result unavailable.")
        if tuple(slot.participant_ordinal for slot in self.slots) != tuple(range(len(self.slots))):
            raise ValueError("Memory recall host result unavailable.")
        if self.fanout_state == "succeeded" and not _host_recall_items_match_slots(
            self.slots, self.items
        ):
            raise ValueError("Memory recall host result unavailable.")


class MemoryAwareAgentRunProfileValidationError(ValueError):
    """Raised when a surface-supplied Memory-aware profile plan is invalid."""


@dataclass(frozen=True, slots=True)
class _MemoryAwareAgentRunMemorySelection:
    """Shared validation for one role-distinct Memory selection."""

    provider_id: str
    memory_scope_id: str
    required: bool = True

    def __post_init__(self) -> None:
        try:
            validate_memory_operation_profile_id("provider_id", self.provider_id)
            validate_memory_operation_profile_id(
                "memory_scope_id",
                self.memory_scope_id,
            )
        except MemoryOperationProfileValidationError:
            raise MemoryAwareAgentRunProfileValidationError(
                "Memory-aware agent profile selection is invalid."
            ) from None
        if type(self.required) is not bool:
            raise MemoryAwareAgentRunProfileValidationError(
                "Memory-aware agent profile selection is invalid."
            )


@dataclass(frozen=True, slots=True)
class AgentRunMemoryRecallSelection(_MemoryAwareAgentRunMemorySelection):
    """One ordered, content-free Memory Recall provider selection."""


@dataclass(frozen=True, slots=True)
class AgentRunMemoryObserveSelection(_MemoryAwareAgentRunMemorySelection):
    """One ordered, content-free Memory Observe provider selection."""


@dataclass(frozen=True, slots=True)
class MemoryAwareAgentRunProfilePlan:
    """Closed surface plan; tuple order supplies participant ordinals."""

    recall: tuple[AgentRunMemoryRecallSelection, ...] = ()
    observe: tuple[AgentRunMemoryObserveSelection, ...] = ()
    schema_version: int = MEMORY_AWARE_AGENT_RUN_PROFILE_PLAN_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if (
            type(self.schema_version) is not int
            or self.schema_version != MEMORY_AWARE_AGENT_RUN_PROFILE_PLAN_SCHEMA_VERSION
            or type(self.recall) is not tuple
            or type(self.observe) is not tuple
            or len(self.recall) > AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS
            or len(self.observe) > AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS
            or any(
                type(selection) is not AgentRunMemoryRecallSelection for selection in self.recall
            )
            or any(
                type(selection) is not AgentRunMemoryObserveSelection for selection in self.observe
            )
        ):
            raise MemoryAwareAgentRunProfileValidationError(
                "Memory-aware agent profile plan is invalid."
            )
        try:
            for selection in (*self.recall, *self.observe):
                selection.__post_init__()
            if len({selection.provider_id for selection in self.recall}) != len(self.recall):
                raise MemoryAwareAgentRunProfileValidationError
            if len({selection.provider_id for selection in self.observe}) != len(self.observe):
                raise MemoryAwareAgentRunProfileValidationError
        except MemoryAwareAgentRunProfileValidationError, TypeError:
            raise MemoryAwareAgentRunProfileValidationError(
                "Memory-aware agent profile plan is invalid."
            ) from None


def _recall_items_match_slots(
    slots: tuple[AgentRunMemoryRecallSlot, ...],
    items: tuple[AgentRunMemoryRecallItem, ...],
) -> bool:
    if len(slots) > AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS:
        return False
    if tuple(slot.participant_ordinal for slot in slots) != tuple(range(len(slots))):
        return False
    expected = tuple(
        (
            slot.provider_id,
            slot.provider_plugin_id,
            slot.participant_ordinal,
            item_ordinal,
        )
        for slot in slots
        if slot.slot_state == "contributed"
        for item_ordinal in range(slot.item_count)
    )
    actual = tuple(
        (
            item.provider_id,
            item.provider_plugin_id,
            item.participant_ordinal,
            item.item_ordinal,
        )
        for item in items
    )
    return actual == expected


def _host_recall_items_match_slots(
    slots: tuple[_AgentRunMemoryRecallHostSlot, ...],
    items: tuple[_AgentRunMemoryRecallHostItem, ...],
) -> bool:
    if tuple(slot.participant_ordinal for slot in slots) != tuple(range(len(slots))):
        return False
    expected = tuple(
        (
            slot.provider_id,
            slot.provider_plugin_id,
            slot.participant_ordinal,
            item_ordinal,
        )
        for slot in slots
        if slot.slot_state == "contributed"
        for item_ordinal in range(slot.item_count)
    )
    actual = tuple(
        (
            item.provider_id,
            item.provider_plugin_id,
            item.participant_ordinal,
            item.item_ordinal,
        )
        for item in items
    )
    return actual == expected


def _valid_identity(value: object) -> bool:
    return (
        type(value) is str
        and _IDENTIFIER_PATTERN.fullmatch(value) is not None
        and len(value.encode("utf-8")) <= _MAX_IDENTIFIER_UTF8_BYTES
    )


def _valid_text(value: object) -> bool:
    return (
        type(value) is str
        and 1 <= len(value) <= MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS
        and _valid_unicode(value)
    )


def _valid_unicode(value: str) -> bool:
    return not any(0xD800 <= ord(character) <= 0xDFFF for character in value)
