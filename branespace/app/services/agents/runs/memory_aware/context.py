from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from threading import RLock, get_ident
from typing import Any

import branespace.app.services.agents.runs.memory_aware.dtos as _memory_aware_dtos
from branespace.app.services.agents.runs.core.context import AgentRunBoundModelAttemptResult
from branespace.app.services.agents.runs.memory_aware.dtos import (
    AgentRunFrozenBaseBlockReference,
    AgentRunMemoryAwareOperationBindingContext,
    AgentRunMemoryItemHandle,
    AgentRunMemoryRecallItem,
    AgentRunMemoryRecallResult,
    AgentRunMemoryRecallSlot,
)
from branespace.app.services.models.inference.dtos import BoundModelInferenceInvocationResult
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_BOUND_MODEL_ATTEMPT_STATES,
)
from branespace.kernel.domain.models.model_inference import ModelInferenceRequest
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import (
    to_json_compatible as _to_json_compatible,
)

__all__ = (
    "AgentRunFrozenBaseBlockReference",
    "AgentRunMemoryAwareContextUnavailable",
    "AgentRunMemoryAwareOperationBindingContext",
    "AgentRunMemoryAwareProviderInvocationContext",
    "AgentRunMemoryItemHandle",
    "AgentRunMemoryRecallItem",
    "AgentRunMemoryRecallResult",
    "AgentRunMemoryRecallSlot",
)

_AgentRunMemoryRecallHostItem = _memory_aware_dtos._AgentRunMemoryRecallHostItem
_AgentRunMemoryRecallHostResult = _memory_aware_dtos._AgentRunMemoryRecallHostResult
_AgentRunMemoryRecallHostSlot = _memory_aware_dtos._AgentRunMemoryRecallHostSlot
_BOUND_MODEL_PROVIDER_INVOCATION_STATES = frozenset(
    ("succeeded", "provider_failed", "response_invalid", "unavailable")
)
_STRICT_CHILD_ATTEMPT_PREFIX_MATRIX = {
    "succeeded": frozenset(((True, 4),)),
    "failed": frozenset(((True, 4),)),
    "response_invalid": frozenset(((True, 4),)),
    "request_invalid": frozenset(((False, 0),)),
    "authority_denied": frozenset(((False, 0), (True, 1), (True, 2))),
    "unavailable": frozenset(((False, 0), (True, 0), (True, 1), (True, 2))),
    "provenance_invalid": frozenset(((True, 1), (True, 2), (True, 3))),
    "outcome_unknown": frozenset(((True, 0), (True, 1), (True, 2), (True, 3))),
}
_CONTEXT_UNAVAILABLE_REASON = "Memory-aware agent run context unavailable."
_MISSING = object()


class AgentRunMemoryAwareContextUnavailable(RuntimeError):
    """Raised when a Memory-aware provider operation cannot continue safely."""


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemorySelectionSlotEvidence:
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    participant_required: bool
    slot_state: str
    recalled_item_count: int
    selected_item_count: int


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemorySelectionEvidence:
    schema_version: int
    recall_attempted: bool
    base_block_count: int
    recall_slot_count: int
    recalled_memory_item_count: int
    selected_reference_count: int
    selected_base_block_count: int
    selected_memory_item_count: int
    slots: tuple[_AgentRunMemorySelectionSlotEvidence, ...]


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareModelAttemptEvidence:
    attempt_state: str
    provider_invocation_state: str
    child_model_invocation_id: str | None
    intent_event_id: str | None
    intent_event_sequence: int | None
    started_event_id: str | None
    started_event_sequence: int | None
    terminal_event_id: str | None
    terminal_event_sequence: int | None
    trace_event_id: str | None
    trace_event_sequence: int | None

    def __post_init__(self) -> None:
        _validate_model_attempt_evidence(self)

    @property
    def complete(self) -> bool:
        return all(link is not None for link in self.event_links)

    @property
    def event_links(
        self,
    ) -> tuple[
        tuple[str, int] | None,
        tuple[str, int] | None,
        tuple[str, int] | None,
        tuple[str, int] | None,
    ]:
        return (
            _event_link(self.intent_event_id, self.intent_event_sequence),
            _event_link(self.started_event_id, self.started_event_sequence),
            _event_link(self.terminal_event_id, self.terminal_event_sequence),
            _event_link(self.trace_event_id, self.trace_event_sequence),
        )

    @classmethod
    def from_agent_run_attempt(
        cls,
        attempt: AgentRunBoundModelAttemptResult,
    ) -> _AgentRunMemoryAwareModelAttemptEvidence:
        if (
            type(attempt) is not AgentRunBoundModelAttemptResult
            or type(attempt.provider_result) is not BoundModelInferenceInvocationResult
        ):
            raise ValueError("Memory-aware bound model attempt unavailable.")
        intent_event_id, intent_event_sequence = _event_identity(attempt.intent_event)
        started_event_id, started_event_sequence = _event_identity(attempt.started_event)
        terminal_event_id, terminal_event_sequence = _event_identity(attempt.terminal_event)
        trace_event_id, trace_event_sequence = _event_identity(attempt.trace_event)
        return cls(
            attempt_state=attempt.attempt_state,
            provider_invocation_state=attempt.provider_result.invocation_state,
            child_model_invocation_id=attempt.child_model_invocation_id,
            intent_event_id=intent_event_id,
            intent_event_sequence=intent_event_sequence,
            started_event_id=started_event_id,
            started_event_sequence=started_event_sequence,
            terminal_event_id=terminal_event_id,
            terminal_event_sequence=terminal_event_sequence,
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
        )


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareHostModelAttemptResult:
    provider_result: BoundModelInferenceInvocationResult = field(repr=False, compare=False)
    attempt_evidence: _AgentRunMemoryAwareModelAttemptEvidence = field(repr=False)

    def __post_init__(self) -> None:
        _validate_host_model_attempt_result(self.provider_result, self.attempt_evidence)

    @classmethod
    def from_agent_run_attempt(
        cls,
        attempt: AgentRunBoundModelAttemptResult,
    ) -> _AgentRunMemoryAwareHostModelAttemptResult:
        if type(attempt) is not AgentRunBoundModelAttemptResult:
            raise ValueError("Memory-aware bound model attempt unavailable.")
        return cls(
            provider_result=attempt.provider_result,
            attempt_evidence=_AgentRunMemoryAwareModelAttemptEvidence.from_agent_run_attempt(
                attempt
            ),
        )


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareControllerSnapshot:
    base_block_registration_attempt_count: int
    recall_callback_attempt_count: int
    model_callback_attempt_count: int
    base_block_registration_completed: bool
    recall_callback_completed: bool
    model_callback_completed: bool
    base_block_count: int
    recall_slot_count: int
    recalled_memory_item_count: int
    recall_fanout_state: str | None
    poisoned: bool
    fatal_stored: bool
    selection_evidence: _AgentRunMemorySelectionEvidence | None
    model_attempt: _AgentRunMemoryAwareModelAttemptEvidence | None = field(default=None, repr=False)


class _AgentRunMemoryAwareInvocationController:
    """Owns one thread-affine, content-revocable Memory-aware callback membrane."""

    __slots__ = (
        "_active",
        "_base_block_count",
        "_base_block_registration_attempt_count",
        "_base_block_registration_completed",
        "_base_blocks",
        "_fatal",
        "_frozen_snapshot",
        "_host_model_callback",
        "_host_recall_callback",
        "_in_flight",
        "_lock",
        "_memory_items",
        "_model_attempt",
        "_model_callback_attempt_count",
        "_model_callback_completed",
        "_owner_thread_id",
        "_poisoned",
        "_recall_callback_attempt_count",
        "_recall_callback_completed",
        "_recall_fanout_state",
        "_recall_slot_count",
        "_recall_slots",
        "_recalled_memory_item_count",
        "_selection_evidence",
    )

    def __init__(
        self,
        *,
        host_recall_callback: Callable[[], _AgentRunMemoryRecallHostResult],
        host_model_callback: Callable[
            [dict[str, Any], _AgentRunMemorySelectionEvidence],
            _AgentRunMemoryAwareHostModelAttemptResult,
        ],
    ) -> None:
        if not callable(host_recall_callback):
            raise TypeError("host_recall_callback must be callable.")
        if not callable(host_model_callback):
            raise TypeError("host_model_callback must be callable.")
        self._active = True
        self._base_block_count = 0
        self._base_block_registration_attempt_count = 0
        self._base_block_registration_completed = False
        self._base_blocks: dict[AgentRunFrozenBaseBlockReference, str] = {}
        self._fatal: BaseException | None = None
        self._frozen_snapshot: _AgentRunMemoryAwareControllerSnapshot | None = None
        self._host_model_callback = host_model_callback
        self._host_recall_callback = host_recall_callback
        self._in_flight = False
        self._lock = RLock()
        self._memory_items: dict[AgentRunMemoryItemHandle, tuple[str, int]] = {}
        self._model_attempt: _AgentRunMemoryAwareModelAttemptEvidence | None = None
        self._model_callback_attempt_count = 0
        self._model_callback_completed = False
        self._owner_thread_id = get_ident()
        self._poisoned = False
        self._recall_callback_attempt_count = 0
        self._recall_callback_completed = False
        self._recall_fanout_state: str | None = None
        self._recall_slot_count = 0
        self._recall_slots: tuple[AgentRunMemoryRecallSlot, ...] = ()
        self._recalled_memory_item_count = 0
        self._selection_evidence: _AgentRunMemorySelectionEvidence | None = None

    def seal_base_blocks(
        self,
        *args: object,
        **kwargs: object,
    ) -> tuple[AgentRunFrozenBaseBlockReference, ...]:
        with self._lock:
            self._begin_base_block_registration_locked()

        try:
            if (
                len(args) > 1
                or set(kwargs) - {"blocks"}
                or (args and "blocks" in kwargs)
                or (not args and "blocks" not in kwargs)
            ):
                raise ValueError
            blocks = args[0] if args else kwargs["blocks"]
            request = ModelInferenceRequest.from_payload(
                {
                    "schema_version": 1,
                    "input": list(blocks) if type(blocks) is tuple else blocks,
                    "metadata": {},
                }
            )
            if type(blocks) is not tuple:
                raise ValueError
            texts = request.text_inputs
            references = tuple(AgentRunFrozenBaseBlockReference() for _text in texts)
            base_blocks = dict(zip(references, texts, strict=True))
        except Exception:
            self._fail_current_operation()
            raise _unavailable() from None
        except BaseException as exc:
            self._record_fatal_and_revoke(exc)
            raise

        with self._lock:
            if not self._active or self._poisoned or not self._in_flight:
                raise _unavailable()
            self._base_blocks = base_blocks
            self._base_block_count = len(base_blocks)
            self._base_block_registration_completed = True
            self._in_flight = False
        return references

    def recall_bound_memory(self, *args: object, **kwargs: object) -> AgentRunMemoryRecallResult:
        with self._lock:
            self._begin_recall_locked()
            host_recall_callback = self._host_recall_callback

        try:
            if args or kwargs:
                raise ValueError
            host_result = host_recall_callback()
            if type(host_result) is not _AgentRunMemoryRecallHostResult:
                raise TypeError
            if host_result.fanout_state != "succeeded":
                raise _RecallFailed(host_result.fanout_state)
            visible_result, memory_items = _visible_recall_result(host_result)
        except _RecallFailed as exc:
            self._fail_recall(exc.fanout_state)
            raise _unavailable() from None
        except Exception:
            self._fail_current_operation()
            raise _unavailable() from None
        except BaseException as exc:
            self._record_fatal_and_revoke(exc)
            raise

        with self._lock:
            self._recall_slot_count = len(visible_result.slots)
            self._recalled_memory_item_count = len(visible_result.items)
            self._recall_fanout_state = host_result.fanout_state
            self._recall_callback_completed = True
            if not self._active or self._poisoned or not self._in_flight:
                raise _unavailable()
            self._memory_items = memory_items
            self._recall_slots = visible_result.slots
            self._in_flight = False
        return visible_result

    def invoke_bound_model_inference(
        self,
        *args: object,
        **kwargs: object,
    ) -> BoundModelInferenceInvocationResult:
        with self._lock:
            self._begin_model_locked()

        try:
            if (
                len(args) > 1
                or set(kwargs) - {"layout", "generation"}
                or (args and "layout" in kwargs)
                or (not args and "layout" not in kwargs)
            ):
                raise ValueError
            layout = args[0] if args else kwargs["layout"]
            generation = kwargs.get("generation")
            payload, selection_evidence = self._resolve_model_request(layout, generation)
        except Exception:
            self._fail_current_operation()
            raise _unavailable() from None
        except BaseException as exc:
            self._record_fatal_and_revoke(exc)
            raise

        with self._lock:
            if not self._active or self._poisoned or not self._in_flight:
                raise _unavailable()
            self._selection_evidence = selection_evidence
            host_model_callback = self._host_model_callback

        try:
            host_result = host_model_callback(payload, selection_evidence)
            if type(host_result) is not _AgentRunMemoryAwareHostModelAttemptResult:
                raise TypeError
            host_result.__post_init__()
            captured_attempt = host_result.attempt_evidence
        except Exception:
            self._fail_current_operation()
            raise _unavailable() from None
        except BaseException as exc:
            self._record_fatal_and_revoke(exc)
            raise

        with self._lock:
            self._model_attempt = captured_attempt
            self._model_callback_completed = True
            if not self._active or self._poisoned or not self._in_flight:
                raise _unavailable()
            self._in_flight = False
        return host_result.provider_result

    def freeze_and_revoke(self) -> _AgentRunMemoryAwareControllerSnapshot:
        with self._lock:
            if self._frozen_snapshot is None:
                if self._active and (get_ident() != self._owner_thread_id or self._in_flight):
                    self._poison_and_revoke_locked()
                else:
                    self._active = False
                    self._revoke_content_locked()
                self._frozen_snapshot = _AgentRunMemoryAwareControllerSnapshot(
                    base_block_registration_attempt_count=(
                        self._base_block_registration_attempt_count
                    ),
                    recall_callback_attempt_count=self._recall_callback_attempt_count,
                    model_callback_attempt_count=self._model_callback_attempt_count,
                    base_block_registration_completed=(self._base_block_registration_completed),
                    recall_callback_completed=self._recall_callback_completed,
                    model_callback_completed=self._model_callback_completed,
                    base_block_count=self._base_block_count,
                    recall_slot_count=self._recall_slot_count,
                    recalled_memory_item_count=self._recalled_memory_item_count,
                    recall_fanout_state=self._recall_fanout_state,
                    poisoned=self._poisoned,
                    fatal_stored=self._fatal is not None,
                    selection_evidence=self._selection_evidence,
                    model_attempt=self._model_attempt,
                )
            return self._frozen_snapshot

    def raise_stored_fatal(self) -> None:
        with self._lock:
            fatal = self._fatal
        if fatal is not None:
            raise fatal

    def _begin_base_block_registration_locked(self) -> None:
        self._require_available_owner_locked()
        if self._base_block_registration_attempt_count >= 1:
            self._poison_and_revoke_locked()
            raise _unavailable()
        self._base_block_registration_attempt_count += 1
        if self._recall_callback_attempt_count or self._model_callback_attempt_count:
            self._poison_and_revoke_locked()
            raise _unavailable()
        self._in_flight = True

    def _begin_recall_locked(self) -> None:
        self._require_available_owner_locked()
        if self._recall_callback_attempt_count >= 1:
            self._poison_and_revoke_locked()
            raise _unavailable()
        self._recall_callback_attempt_count += 1
        if not self._base_block_registration_completed or self._model_callback_attempt_count:
            self._poison_and_revoke_locked()
            raise _unavailable()
        self._in_flight = True

    def _begin_model_locked(self) -> None:
        self._require_available_owner_locked()
        if self._model_callback_attempt_count >= 1:
            self._poison_and_revoke_locked()
            raise _unavailable()
        self._model_callback_attempt_count += 1
        if not self._base_block_registration_completed:
            self._poison_and_revoke_locked()
            raise _unavailable()
        self._in_flight = True

    def _require_available_owner_locked(self) -> None:
        if not self._active:
            raise _unavailable()
        if self._poisoned or get_ident() != self._owner_thread_id or self._in_flight:
            self._poison_and_revoke_locked()
            raise _unavailable()

    def _resolve_model_request(
        self,
        layout: object,
        generation: object,
    ) -> tuple[dict[str, Any], _AgentRunMemorySelectionEvidence]:
        if type(layout) is not tuple or not layout:
            raise ValueError

        with self._lock:
            base_blocks = dict(self._base_blocks)
            memory_items = dict(self._memory_items)
            recall_slots = self._recall_slots
            recall_attempted = self._recall_callback_completed

        selected_ids: set[int] = set()
        selected_blocks: list[dict[str, str]] = []
        selected_base_count = 0
        selected_memory_count = 0
        selected_memory_counts: dict[int, int] = {}

        for reference in tuple.__iter__(layout):
            reference_id = id(reference)
            if reference_id in selected_ids:
                raise ValueError
            selected_ids.add(reference_id)
            if type(reference) is AgentRunFrozenBaseBlockReference:
                text = base_blocks.get(reference, _MISSING)
                if text is _MISSING:
                    raise ValueError
                selected_base_count += 1
            elif type(reference) is AgentRunMemoryItemHandle:
                item = memory_items.get(reference, _MISSING)
                if item is _MISSING:
                    raise ValueError
                text, participant_ordinal = item
                selected_memory_count += 1
                selected_memory_counts[participant_ordinal] = (
                    selected_memory_counts.get(participant_ordinal, 0) + 1
                )
            else:
                raise ValueError
            selected_blocks.append({"type": "text", "text": text})

        raw_payload: dict[str, Any] = {
            "schema_version": 1,
            "input": selected_blocks,
            "metadata": {},
        }
        if generation is not None:
            raw_payload["generation"] = generation
        validated_request = ModelInferenceRequest.from_payload(raw_payload)
        payload = _to_json_compatible(validated_request.payload)
        if type(payload) is not dict:
            raise TypeError

        evidence_slots = tuple(
            _AgentRunMemorySelectionSlotEvidence(
                provider_id=slot.provider_id,
                provider_plugin_id=slot.provider_plugin_id,
                participant_ordinal=slot.participant_ordinal,
                participant_required=slot.participant_required,
                slot_state=slot.slot_state,
                recalled_item_count=slot.item_count,
                selected_item_count=selected_memory_counts.get(slot.participant_ordinal, 0),
            )
            for slot in recall_slots
        )
        evidence = _AgentRunMemorySelectionEvidence(
            schema_version=1,
            recall_attempted=recall_attempted,
            base_block_count=self._base_block_count,
            recall_slot_count=len(recall_slots),
            recalled_memory_item_count=self._recalled_memory_item_count,
            selected_reference_count=len(layout),
            selected_base_block_count=selected_base_count,
            selected_memory_item_count=selected_memory_count,
            slots=evidence_slots,
        )
        return payload, evidence

    def _fail_current_operation(self) -> None:
        with self._lock:
            self._poison_and_revoke_locked()

    def _fail_recall(self, fanout_state: str) -> None:
        with self._lock:
            self._recall_fanout_state = fanout_state
            self._recall_callback_completed = True
            self._poison_and_revoke_locked()

    def _record_fatal_and_revoke(self, exc: BaseException) -> None:
        with self._lock:
            if self._fatal is None:
                self._fatal = exc
            self._poison_and_revoke_locked()

    def _poison_and_revoke_locked(self) -> None:
        self._active = False
        self._poisoned = True
        self._in_flight = False
        self._revoke_content_locked()

    def _revoke_content_locked(self) -> None:
        self._host_recall_callback = _revoked_recall_callback
        self._host_model_callback = _revoked_model_callback
        self._base_blocks.clear()
        self._memory_items.clear()
        self._recall_slots = ()


class AgentRunMemoryAwareProviderInvocationContext:
    __slots__ = ("_controller", "_operation_binding_context")

    def __init__(
        self,
        *,
        operation_binding_context: AgentRunMemoryAwareOperationBindingContext,
        controller: _AgentRunMemoryAwareInvocationController,
    ) -> None:
        if not isinstance(operation_binding_context, AgentRunMemoryAwareOperationBindingContext):
            raise TypeError(
                "operation_binding_context must be an AgentRunMemoryAwareOperationBindingContext."
            )
        if not isinstance(controller, _AgentRunMemoryAwareInvocationController):
            raise TypeError("controller must be a Memory-aware invocation controller.")
        self._operation_binding_context = operation_binding_context
        self._controller = controller

    @property
    def operation_binding_context(self) -> AgentRunMemoryAwareOperationBindingContext:
        return self._operation_binding_context

    def seal_base_blocks(
        self,
        *args: object,
        **kwargs: object,
    ) -> tuple[AgentRunFrozenBaseBlockReference, ...]:
        return self._controller.seal_base_blocks(*args, **kwargs)

    def recall_bound_memory(self, *args: object, **kwargs: object) -> AgentRunMemoryRecallResult:
        return self._controller.recall_bound_memory(*args, **kwargs)

    def invoke_bound_model_inference(
        self,
        *args: object,
        **kwargs: object,
    ) -> BoundModelInferenceInvocationResult:
        """Invoke with positional or keyword ``layout`` and optional ``generation``."""

        return self._controller.invoke_bound_model_inference(*args, **kwargs)

    def _freeze_and_revoke(self) -> _AgentRunMemoryAwareControllerSnapshot:
        return self._controller.freeze_and_revoke()

    def _raise_stored_fatal(self) -> None:
        self._controller.raise_stored_fatal()


class _RecallFailed(Exception):
    def __init__(self, fanout_state: str) -> None:
        super().__init__()
        self.fanout_state = fanout_state


def _validate_host_model_attempt_result(
    provider_result: object,
    evidence: object,
) -> None:
    if (
        type(provider_result) is not BoundModelInferenceInvocationResult
        or type(evidence) is not _AgentRunMemoryAwareModelAttemptEvidence
        or provider_result.invocation_state != evidence.provider_invocation_state
    ):
        raise ValueError("Memory-aware bound model attempt unavailable.")
    evidence.__post_init__()

    if (evidence.attempt_state == "succeeded") != (provider_result.response_envelope is not None):
        raise ValueError("Memory-aware bound model attempt unavailable.")

    trace_link = _event_link(evidence.trace_event_id, evidence.trace_event_sequence)
    if trace_link is None:
        if (
            provider_result.trace_state != "failed"
            or provider_result.trace_event_id is not None
            or provider_result.trace_event_sequence is not None
        ):
            raise ValueError("Memory-aware bound model attempt unavailable.")
    elif (
        provider_result.trace_state != "recorded"
        or provider_result.trace_event_id != trace_link[0]
        or provider_result.trace_event_sequence != trace_link[1]
    ):
        raise ValueError("Memory-aware bound model attempt unavailable.")


def _validate_model_attempt_evidence(evidence: object) -> None:
    if (
        type(evidence) is not _AgentRunMemoryAwareModelAttemptEvidence
        or type(evidence.attempt_state) is not str
        or evidence.attempt_state not in AGENT_RUN_BOUND_MODEL_ATTEMPT_STATES
        or type(evidence.provider_invocation_state) is not str
        or evidence.provider_invocation_state not in _BOUND_MODEL_PROVIDER_INVOCATION_STATES
    ):
        raise ValueError("Memory-aware bound model attempt unavailable.")

    expected_provider_state = {
        "succeeded": "succeeded",
        "failed": "provider_failed",
        "response_invalid": "response_invalid",
    }.get(evidence.attempt_state, "unavailable")
    if evidence.provider_invocation_state != expected_provider_state:
        raise ValueError("Memory-aware bound model attempt unavailable.")

    child_model_invocation_id = evidence.child_model_invocation_id
    if child_model_invocation_id is not None and (
        type(child_model_invocation_id) is not str
        or not child_model_invocation_id
        or child_model_invocation_id != child_model_invocation_id.strip()
    ):
        raise ValueError("Memory-aware bound model attempt unavailable.")

    event_links = evidence.event_links
    first_gap = next(
        (index for index, event_link in enumerate(event_links) if event_link is None),
        len(event_links),
    )
    if any(event_link is not None for event_link in event_links[first_gap:]):
        raise ValueError("Memory-aware bound model attempt unavailable.")
    prefix_shape = (child_model_invocation_id is not None, first_gap)
    allowed_prefix_shapes = _STRICT_CHILD_ATTEMPT_PREFIX_MATRIX.get(evidence.attempt_state)
    if allowed_prefix_shapes is None or prefix_shape not in allowed_prefix_shapes:
        raise ValueError("Memory-aware bound model attempt unavailable.")
    present_event_ids = tuple(event_link[0] for event_link in event_links if event_link is not None)
    if len(set(present_event_ids)) != len(present_event_ids):
        raise ValueError("Memory-aware bound model attempt unavailable.")
    present_sequences = tuple(event_link[1] for event_link in event_links if event_link is not None)
    if any(
        present_sequences[index] >= present_sequences[index + 1]
        for index in range(len(present_sequences) - 1)
    ):
        raise ValueError("Memory-aware bound model attempt unavailable.")


def _event_identity(event: object) -> tuple[str | None, int | None]:
    if event is None:
        return None, None
    if type(event) is not Event:
        raise ValueError("Memory-aware bound model attempt unavailable.")
    return event.id, event.sequence


def _event_link(event_id: object, event_sequence: object) -> tuple[str, int] | None:
    if event_id is None and event_sequence is None:
        return None
    if (
        type(event_id) is not str
        or not event_id
        or event_id != event_id.strip()
        or type(event_sequence) is not int
        or event_sequence < 1
    ):
        raise ValueError("Memory-aware bound model attempt unavailable.")
    return event_id, event_sequence


def _visible_recall_result(
    host_result: _AgentRunMemoryRecallHostResult,
) -> tuple[
    AgentRunMemoryRecallResult,
    dict[AgentRunMemoryItemHandle, tuple[str, int]],
]:
    slots = tuple(
        AgentRunMemoryRecallSlot(
            provider_id=slot.provider_id,
            provider_plugin_id=slot.provider_plugin_id,
            participant_ordinal=slot.participant_ordinal,
            participant_required=slot.participant_required,
            slot_state=slot.slot_state,
            item_count=slot.item_count,
        )
        for slot in host_result.slots
    )
    memory_items: dict[AgentRunMemoryItemHandle, tuple[str, int]] = {}
    visible_items: list[AgentRunMemoryRecallItem] = []
    for item in host_result.items:
        handle = AgentRunMemoryItemHandle()
        memory_items[handle] = (item.text, item.participant_ordinal)
        visible_items.append(
            AgentRunMemoryRecallItem(
                provider_id=item.provider_id,
                provider_plugin_id=item.provider_plugin_id,
                participant_ordinal=item.participant_ordinal,
                item_ordinal=item.item_ordinal,
                text=item.text,
                handle=handle,
            )
        )
    result = AgentRunMemoryRecallResult(slots=slots, items=tuple(visible_items))
    return result, memory_items


def _unavailable() -> AgentRunMemoryAwareContextUnavailable:
    return AgentRunMemoryAwareContextUnavailable(_CONTEXT_UNAVAILABLE_REASON)


def _revoked_recall_callback() -> _AgentRunMemoryRecallHostResult:
    raise _unavailable()


def _revoked_model_callback(
    _payload: dict[str, Any],
    _selection_evidence: _AgentRunMemorySelectionEvidence,
) -> _AgentRunMemoryAwareHostModelAttemptResult:
    raise _unavailable()
