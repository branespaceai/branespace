"""Closed process-local contracts for the ADR-123 bound-Memory callback."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMemoryRecallExecutor,
    SequentialMemoryRecallMoveFacts,
    SequentialMoveCallbackResult,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    validate_agent_run_sequential_move_metadata_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    parse_memory_operation_intent_payload,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_MAX_ITEM_COUNT,
    MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS,
    MEMORY_RECALL_MAX_OUTPUT_UTF8_BYTES,
)
from branespace.kernel.domain.substrate.branes import Relation, RelationParticipant
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.ports.substrate.transactions import TransactionScope

SEQUENTIAL_AGENT_EXECUTION_PROFILE = AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE
SEQUENTIAL_MEMORY_RECALL_MOVE_METADATA_SCHEMA_ID = "agent.run.sequential.move_metadata.v1"
SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE = "core.move.attempted_memory_recall"
SEQUENTIAL_MEMORY_RECALL_RESULT_SCHEMA_ID = "agent.run.sequential.memory_recall_result.v1"

_READY_STATES = frozenset({"empty", "contributed"})
_CALLBACK_FAILURE_REASONS = frozenset(
    {
        "authority_denied",
        "binding_changed",
        "unavailable",
        "provider_failed",
        "response_invalid",
        "protocol_invalid",
    }
)
_RECALL_UNAVAILABLE_REASON = "sequential Memory Recall unavailable."
_RECALL_FAILED_REASON = "sequential Memory Recall failed."


class SequentialMemoryRecallUnavailable(RuntimeError):
    """The callback is disabled, spent, off-thread, or structurally invalid."""


class SequentialMemoryRecallFailed(RuntimeError):
    """The exact bound Recall reached a known fatal callback result."""

    def __init__(self, reason: str) -> None:
        if reason not in _CALLBACK_FAILURE_REASONS:
            raise ValueError("Memory Recall failure reason is invalid.")
        super().__init__(_RECALL_FAILED_REASON)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class SequentialMemoryRecallIdentity:
    """Content-free identities copied from one exact bound sequential Run."""

    invocation_id: str
    run_id: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    binding_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    delegation_id: str
    delegation_scope_digest: str
    delegation_revision_at_admission: int
    memory_provider_id: str
    memory_plugin_id: str
    memory_binding_digest: str
    memory_authority_scope_digest: str
    execution_profile: str = SEQUENTIAL_AGENT_EXECUTION_PROFILE

    def __post_init__(self) -> None:
        _require_uuid("invocation_id", self.invocation_id)
        _require_uuid("run_id", self.run_id)
        _require_uuid("delegation_id", self.delegation_id)
        for field_name in (
            "agent_provider_id",
            "agent_provider_plugin_id",
            "authority_scope_schema_id",
            "memory_provider_id",
            "memory_plugin_id",
        ):
            _require_identity(field_name, getattr(self, field_name))
        _require_digest("binding_digest", self.binding_digest)
        _require_digest("authority_scope_digest", self.authority_scope_digest)
        _require_digest("delegation_scope_digest", self.delegation_scope_digest)
        if (
            type(self.delegation_revision_at_admission) is not int
            or self.delegation_revision_at_admission < 1
        ):
            raise ValueError("delegation_revision_at_admission must be positive.")
        _require_digest("memory_binding_digest", self.memory_binding_digest)
        _require_digest(
            "memory_authority_scope_digest",
            self.memory_authority_scope_digest,
        )
        if self.execution_profile not in AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES:
            raise ValueError("execution_profile is not a supported sequential profile.")

    def move_metadata(self) -> Mapping[str, Any]:
        return validate_agent_run_sequential_move_metadata_payload(
            {
                "schema_id": SEQUENTIAL_MEMORY_RECALL_MOVE_METADATA_SCHEMA_ID,
                "schema_version": 1,
                "invocation_id": self.invocation_id,
                "agent_provider_id": self.agent_provider_id,
                "agent_provider_plugin_id": self.agent_provider_plugin_id,
                "execution_profile": self.execution_profile,
                "binding_digest": self.binding_digest,
                "authority_scope_schema_id": self.authority_scope_schema_id,
                "authority_scope_digest": self.authority_scope_digest,
                "delegation_id": self.delegation_id,
                "delegation_scope_digest": self.delegation_scope_digest,
                "delegation_revision_at_admission": self.delegation_revision_at_admission,
                "move_role": "memory_recall",
                "role_binding_digest": self.memory_binding_digest,
                "memory_provider_id": self.memory_provider_id,
                "memory_plugin_id": self.memory_plugin_id,
                "memory_authority_scope_digest": self.memory_authority_scope_digest,
                "payload_persisted": False,
                "response_data_persisted": False,
            }
        )


@dataclass(frozen=True, slots=True, repr=False)
class SequentialMemoryRecallItem:
    """Provider-free transient Recall text; item ids, scores, and vectors are absent."""

    item_ordinal: int
    text: str = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.item_ordinal) is not int or self.item_ordinal < 0:
            raise ValueError("item_ordinal must be a nonnegative integer.")
        if (
            type(self.text) is not str
            or not self.text
            or len(self.text) > MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS
        ):
            raise ValueError("Memory Recall item text is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class SequentialMemoryRecallIntentDraft:
    """Exact content-free ADR-121 intent prepared from transferred custody."""

    actor_id: str
    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        _require_identity("actor_id", self.actor_id)
        parsed = parse_memory_operation_intent_payload(self.payload)
        object.__setattr__(self, "payload", freeze_json_like(parsed))


@dataclass(frozen=True, slots=True, repr=False)
class SequentialMemoryRecallEffectResult:
    """Known ADR-121 effect result before the agent Move's atomic T2."""

    state: str
    items: tuple[SequentialMemoryRecallItem, ...] = field(repr=False)
    outcome_payload: Mapping[str, Any] | None = field(default=None, repr=False)
    failure_reason: str | None = None

    def __post_init__(self) -> None:
        if self.state not in _READY_STATES | {"known_failure"}:
            raise ValueError("Memory Recall effect state is invalid.")
        if type(self.items) is not tuple or any(
            type(item) is not SequentialMemoryRecallItem for item in self.items
        ):
            raise TypeError("items must be exact SequentialMemoryRecallItem values.")
        _require_ordered_items(self.items)
        if self.state == "empty" and self.items:
            raise ValueError("empty Memory Recall cannot contain items.")
        if self.state == "contributed" and not self.items:
            raise ValueError("contributed Memory Recall requires items.")
        if self.state in _READY_STATES:
            if self.failure_reason is not None or self.outcome_payload is None:
                raise ValueError("ready Memory Recall requires only an outcome payload.")
        elif self.failure_reason not in _CALLBACK_FAILURE_REASONS:
            raise ValueError("known Memory Recall failure requires a fixed reason.")
        if self.outcome_payload is not None:
            parsed = parse_memory_operation_outcome_payload(self.outcome_payload)
            object.__setattr__(self, "outcome_payload", freeze_json_like(parsed))


@dataclass(frozen=True, slots=True, repr=False)
class SequentialMemoryRecallResult:
    """Provider-free, handle-free result passed to the worker-delivery layer."""

    state: str
    items: tuple[SequentialMemoryRecallItem, ...] = field(repr=False)
    schema_id: str = SEQUENTIAL_MEMORY_RECALL_RESULT_SCHEMA_ID
    schema_version: int = 1

    def __post_init__(self) -> None:
        if self.schema_id != SEQUENTIAL_MEMORY_RECALL_RESULT_SCHEMA_ID:
            raise ValueError("Memory Recall result schema_id is invalid.")
        if self.schema_version != 1:
            raise ValueError("Memory Recall result schema_version is invalid.")
        if self.state not in _READY_STATES:
            raise ValueError("Memory Recall result state is invalid.")
        if type(self.items) is not tuple or any(
            type(item) is not SequentialMemoryRecallItem for item in self.items
        ):
            raise TypeError("Memory Recall result items are invalid.")
        _require_ordered_items(self.items)
        if (self.state == "empty") != (not self.items):
            raise ValueError("Memory Recall result state does not match its items.")


class SequentialBoundMemoryRecallOwner(Protocol):
    """One transferred ADR-121 owner with pin/grant/provider custody."""

    def prepare_intent(
        self,
        *,
        parent_operation_id: str,
        storage_phase=None,
    ) -> SequentialMemoryRecallIntentDraft: ...

    def invoke_once(
        self,
        *,
        original_input: tuple[str, ...],
        move_id: str,
        intent_event_id: str,
        revalidate: Callable[[], str | None],
    ) -> SequentialMemoryRecallEffectResult: ...

    def revoke(self) -> None: ...

    def retire_unused_for_host_freeze(self) -> None: ...


class SequentialMemoryRecallFactLedger(Protocol):
    """Narrow event/relation port used inside the lifecycle owner's transaction."""

    def append_intent_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        actor_id: str,
        payload: Mapping[str, Any],
    ) -> Event: ...

    def append_outcome_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        actor_id: str,
        payload: Mapping[str, Any],
    ) -> Event: ...

    def create_relation_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        relation_type: str,
        participants: tuple[RelationParticipant, ...],
        actor_id: str,
    ) -> Relation: ...

    def get_event(self, event_id: str) -> Event | None: ...

    def get_relation(self, relation_id: str) -> Relation | None: ...


class SequentialMemoryRecallSessionCustody(Protocol):
    """Durable revision read whose value is rechecked by Move admission."""

    def require_callback_delegation_revision(
        self,
        *,
        run_id: str,
        delegation_id: str,
        delegation_scope_digest: str,
        binding_digest: str,
        worker_generation_id: str,
        storage_phase=None,
    ) -> int: ...


class SequentialMemoryRecallMoveLifecycle(Protocol):
    """The role-specific entry on the ADR-123 JIT Move lifecycle owner."""

    def invoke_memory_recall(
        self,
        *,
        move_metadata: Mapping[str, Any],
        facts: SequentialMemoryRecallMoveFacts,
        execute_effect: SequentialMemoryRecallExecutor[SequentialMemoryRecallEffectResult],
    ) -> SequentialMoveCallbackResult[SequentialMemoryRecallEffectResult]: ...


def _require_ordered_items(items: tuple[SequentialMemoryRecallItem, ...]) -> None:
    if len(items) > MEMORY_RECALL_MAX_ITEM_COUNT:
        raise ValueError("Memory Recall item count exceeds its bound.")
    if tuple(item.item_ordinal for item in items) != tuple(range(len(items))):
        raise ValueError("Memory Recall item ordinals must be contiguous and ordered.")
    if sum(len(item.text.encode("utf-8")) for item in items) > MEMORY_RECALL_MAX_OUTPUT_UTF8_BYTES:
        raise ValueError("Memory Recall item bytes exceed their bound.")


def _require_original_input(value: tuple[str, ...]) -> None:
    if type(value) is not tuple or not value:
        raise ValueError("original_input must be a non-empty tuple.")
    for item in value:
        if type(item) is not str or not item:
            raise ValueError("original_input entries must be non-empty strings.")


def _require_identity(field_name: str, value: str) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{field_name} must be a non-empty unpadded string.")


def _require_digest(field_name: str, value: str) -> None:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise ValueError(f"{field_name} must be a canonical sha256 digest.")


def _require_uuid(field_name: str, value: str) -> None:
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except TypeError, ValueError, AttributeError:
        raise ValueError(f"{field_name} must be a canonical UUID.") from None
