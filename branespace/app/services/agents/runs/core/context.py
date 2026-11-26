from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from threading import RLock, get_ident
from types import MappingProxyType
from typing import Any

from branespace.app.services.models.inference.dtos import BoundModelInferenceInvocationResult
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS,
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
    agent_run_execution_profile_uses_conversation_history,
)
from branespace.kernel.domain.agents.sessions.history import ConversationHistoryTurnCandidate
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.substrate.transactions import TransactionScope

_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
BOUND_MODEL_UNAVAILABLE_REASON = "bound model inference unavailable."


class AgentRunContextUnavailable(RuntimeError):
    """Raised when an agent-run operation callback is outside its active scope."""


class AgentRunConversationHistoryAuthorityDenied(AgentRunContextUnavailable):
    """Host-owned history authority failed before the next custody boundary."""


@dataclass(frozen=True, slots=True)
class AgentRunOperationBindingContext:
    schema_version: int
    execution_profile: str
    binding_digest: str

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("schema_version is unsupported.")
        if self.execution_profile not in AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES:
            raise ValueError("execution_profile is unsupported.")
        if _DIGEST_PATTERN.fullmatch(self.binding_digest) is None:
            raise ValueError("binding_digest must be a sha256 digest.")


@dataclass(frozen=True, slots=True)
class AgentRunBoundModelAttemptResult:
    attempt_state: str
    provider_result: BoundModelInferenceInvocationResult
    child_model_invocation_id: str | None = None
    intent_event: Any | None = field(default=None, repr=False, compare=False)
    started_event: Any | None = field(default=None, repr=False, compare=False)
    terminal_event: Any | None = field(default=None, repr=False, compare=False)
    trace_event: Any | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class AgentRunConversationHistorySourceMessage:
    message_id: str
    role: str
    text_blocks: tuple[str, ...]
    content_object_id: str | None = field(default=None, kw_only=True)
    text_metadata: tuple[int, int, str] | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        if not isinstance(self.message_id, str) or not self.message_id.strip():
            raise ValueError("message_id must be non-empty text.")
        if self.role not in {"user", "assistant"}:
            raise ValueError("role is unsupported.")
        if self.text_metadata is not None:
            if (
                self.text_blocks != ()
                or self.content_object_id is None
                or type(self.text_metadata) is not tuple
                or len(self.text_metadata) != 3
                or any(type(value) is not int or value <= 0 for value in self.text_metadata[:2])
                or type(self.text_metadata[2]) is not str
                or len(self.text_metadata[2]) != 64
            ):
                raise ValueError("deferred text metadata is invalid")
        elif (
            not isinstance(self.text_blocks, tuple)
            or not self.text_blocks
            or any(not isinstance(block, str) or not block for block in self.text_blocks)
        ):
            raise ValueError("text_blocks must contain non-empty text.")


@dataclass(frozen=True, slots=True)
class AgentRunConversationHistorySource:
    messages: tuple[AgentRunConversationHistorySourceMessage, ...]
    truncated: bool
    context_owner: object | None = field(default=None, kw_only=True, repr=False, compare=False)

    reasoning_effort: str | None = field(default=None, kw_only=True, repr=False, compare=False)

    # Inert selectors for the answer writer. No message bytes or database lifetime cross the worker.
    selected_turns: tuple[ConversationHistoryTurnCandidate, ...] = field(
        default=(), kw_only=True, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if not isinstance(self.messages, tuple) or not all(
            isinstance(message, AgentRunConversationHistorySourceMessage)
            for message in self.messages
        ):
            raise ValueError("messages must be an immutable source-message tuple.")
        if type(self.truncated) is not bool:
            raise ValueError("truncated must be boolean.")


AgentRunConversationHistoryAuthorityRevalidator = Callable[
    [ConversationStorageSession, TransactionScope],
    None,
]
AgentRunConversationHistorySourceReader = Callable[
    [AgentRunConversationHistoryAuthorityRevalidator],
    AgentRunConversationHistorySource,
]


@dataclass(frozen=True, slots=True)
class AgentRunConversationHistoryMessage:
    handle: str
    role: str
    content: tuple[Mapping[str, str], ...]


@dataclass(frozen=True, slots=True)
class AgentRunConversationHistorySnapshot:
    messages: tuple[AgentRunConversationHistoryMessage, ...]
    truncated: bool
    context_preparation_available: bool = False


@dataclass(frozen=True, slots=True)
class BoundModelControllerSnapshot:
    callback_attempt_count: int
    cardinality_violated: bool
    attempt: AgentRunBoundModelAttemptResult | None
    conversation_history_read: bool = False
    conversation_history_message_ids: tuple[str, ...] = ()
    conversation_history_failure_state: str | None = None


class BoundModelAttemptController:
    """Owns the one thread-affine bound-model attempt for one agent handler call."""

    __slots__ = (
        "_active",
        "_attempt",
        "_attempt_count",
        "_cardinality_violated",
        "_frozen_snapshot",
        "_host_attempt",
        "_history_active",
        "_history_authority_revalidator",
        "_history_content_blocks",
        "_history_current_request_blocks",
        "_history_failure_state",
        "_history_handles",
        "_history_materialization_authority_revalidator",
        "_history_message_ids",
        "_history_read",
        "_history_required",
        "_history_source",
        "_history_source_value",
        "_history_messages",
        "_in_flight",
        "_lock",
        "_owner_thread_id",
    )

    def __init__(
        self,
        host_attempt: Callable[[Any], AgentRunBoundModelAttemptResult],
        *,
        execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
        conversation_history_source: AgentRunConversationHistorySourceReader | None = None,
        conversation_history_materialization_authority_revalidator: (
            AgentRunConversationHistoryAuthorityRevalidator | None
        ) = None,
        conversation_history_authority_revalidator: Callable[[], None] | None = None,
        conversation_history_current_request_blocks: tuple[Mapping[str, Any], ...] = (),
    ) -> None:
        if not callable(host_attempt):
            raise TypeError("host_attempt must be callable.")
        self._active = True
        self._attempt: AgentRunBoundModelAttemptResult | None = None
        self._attempt_count = 0
        self._cardinality_violated = False
        self._frozen_snapshot: BoundModelControllerSnapshot | None = None
        self._host_attempt = host_attempt
        self._history_active = True
        self._history_authority_revalidator = conversation_history_authority_revalidator
        self._history_content_blocks: tuple[Mapping[str, str], ...] = ()
        self._history_handles: tuple[str, ...] = ()
        self._history_failure_state: str | None = None
        self._history_materialization_authority_revalidator = (
            conversation_history_materialization_authority_revalidator
        )
        self._history_message_ids: tuple[str, ...] = ()
        self._history_read = False
        self._history_required = agent_run_execution_profile_uses_conversation_history(
            execution_profile
        )
        if (
            not isinstance(conversation_history_current_request_blocks, tuple)
            or any(
                not isinstance(block, Mapping)
                for block in conversation_history_current_request_blocks
            )
            or (self._history_required and not conversation_history_current_request_blocks)
            or (not self._history_required and conversation_history_current_request_blocks)
        ):
            raise TypeError("conversation_history_current_request_blocks are invalid.")
        self._history_current_request_blocks = conversation_history_current_request_blocks
        self._history_source = conversation_history_source
        self._history_source_value = None
        self._history_messages = ()
        self._in_flight = False
        self._lock = RLock()
        self._owner_thread_id = get_ident()

    def read_bounded_conversation_history(self) -> AgentRunConversationHistorySnapshot:
        with self._lock:
            if self._history_failure_state is not None:
                raise AgentRunContextUnavailable(BOUND_MODEL_UNAVAILABLE_REASON) from None
            if (
                not self._active
                or not self._history_active
                or not self._history_required
                or self._history_read
                or get_ident() != self._owner_thread_id
                or self._in_flight
                or self._history_source is None
                or self._history_materialization_authority_revalidator is None
                or self._history_authority_revalidator is None
            ):
                self._cardinality_violated = True
                raise AgentRunContextUnavailable(BOUND_MODEL_UNAVAILABLE_REASON) from None
            self._history_read = True
            self._in_flight = True
            source_reader = self._history_source
            authority_revalidator = self._history_materialization_authority_revalidator
            custody_authority_revalidator = self._history_authority_revalidator

        try:
            source = source_reader(authority_revalidator)
            if not isinstance(source, AgentRunConversationHistorySource):
                raise TypeError("conversation history source returned an invalid result.")
            handles = tuple(f"history_{uuid.uuid4().hex}" for _ in source.messages)
            messages = tuple(
                AgentRunConversationHistoryMessage(
                    handle=handle,
                    role=message.role,
                    content=tuple(
                        MappingProxyType({"type": "text", "text": block})
                        for block in (
                            message.text_blocks
                            if message.text_metadata is None
                            else (f"[Branespace deferred history: {handle}]",)
                        )
                    ),
                )
                for handle, message in zip(handles, source.messages, strict=True)
            )
            custody_authority_revalidator()
            with self._lock:
                self._history_content_blocks = tuple(
                    block for message in messages for block in message.content
                )
                self._history_handles = handles
                self._history_source_value = source
                self._history_messages = messages
                self._history_message_ids = tuple(message.message_id for message in source.messages)
            return AgentRunConversationHistorySnapshot(
                messages=messages,
                truncated=source.truncated,
                context_preparation_available=source.context_owner is not None,
            )
        except Exception as exc:
            with self._lock:
                self._history_failure_state = (
                    "authority_denied"
                    if isinstance(exc, AgentRunConversationHistoryAuthorityDenied)
                    else "unavailable"
                )
            raise AgentRunContextUnavailable(BOUND_MODEL_UNAVAILABLE_REASON) from None
        finally:
            with self._lock:
                self._in_flight = False

    def invoke(
        self,
        payload: Any,
        *,
        conversation_history_handles: tuple[str, ...] = (),
        conversation_history_groups: tuple[tuple[int, int], ...] = (),
    ) -> BoundModelInferenceInvocationResult:
        with self._lock:
            if not self._active or self._history_failure_state is not None:
                raise AgentRunContextUnavailable(BOUND_MODEL_UNAVAILABLE_REASON) from None
            if (
                self._cardinality_violated
                or get_ident() != self._owner_thread_id
                or self._in_flight
                or self._attempt_count >= AGENT_RUN_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS
                or (
                    self._history_required
                    and (
                        not self._history_read
                        or conversation_history_handles != self._history_handles
                        or not _protected_input_blocks_are_preserved(
                            payload,
                            self._history_content_blocks + self._history_current_request_blocks,
                        )
                    )
                )
                or (not self._history_required and conversation_history_handles)
            ):
                self._cardinality_violated = True
                raise AgentRunContextUnavailable(BOUND_MODEL_UNAVAILABLE_REASON) from None
            self._attempt_count += 1
            self._in_flight = True
            authority_revalidator = self._history_authority_revalidator

        try:
            try:
                if self._history_required:
                    if authority_revalidator is None:
                        raise AgentRunContextUnavailable(BOUND_MODEL_UNAVAILABLE_REASON) from None
                    authority_revalidator()
                if (
                    self._history_source_value is not None
                    and self._history_source_value.context_owner is not None
                ):
                    from branespace.app.services.models.context.layout import ConversationTextLayout

                    layout = ConversationTextLayout.capture(
                        source=self._history_source_value,
                        messages=self._history_messages,
                        payload=payload,
                        groups=conversation_history_groups,
                        protected=self._history_current_request_blocks,
                    )
                    attempt = self._host_attempt(payload, context_layout=layout)
                    if attempt.terminal_event is not None:
                        self._history_message_ids = ()
                elif (
                    self._history_source_value is not None
                    and self._history_source_value.reasoning_effort is not None
                ):
                    attempt = self._host_attempt(
                        payload, reasoning_effort=self._history_source_value.reasoning_effort
                    )
                else:
                    attempt = self._host_attempt(payload)
                if not isinstance(attempt, AgentRunBoundModelAttemptResult):
                    raise TypeError("host attempt returned an invalid result.")
            except Exception:
                attempt = unavailable_attempt_result()
            with self._lock:
                self._attempt = attempt
            return attempt.provider_result
        finally:
            with self._lock:
                self._in_flight = False

    def freeze_and_revoke(self) -> BoundModelControllerSnapshot:
        with self._lock:
            if self._frozen_snapshot is None:
                self._active = False
                self._history_active = False
                self._host_attempt = revoked_host_attempt
                self._history_authority_revalidator = None
                self._history_materialization_authority_revalidator = None
                self._history_source = None
                self._history_source_value = None
                self._history_messages = ()
                self._frozen_snapshot = BoundModelControllerSnapshot(
                    callback_attempt_count=self._attempt_count,
                    cardinality_violated=self._cardinality_violated,
                    attempt=self._attempt,
                    conversation_history_read=self._history_read,
                    conversation_history_message_ids=(
                        self._history_message_ids if self._attempt is not None else ()
                    ),
                    conversation_history_failure_state=self._history_failure_state,
                )
            return self._frozen_snapshot


class AgentRunProviderInvocationContext:
    __slots__ = (
        "_activity_active",
        "_activity_lock",
        "_activity_owner_thread_id",
        "_activity_sink",
        "_controller",
        "_operation_binding_context",
    )

    def __init__(
        self,
        *,
        operation_binding_context: AgentRunOperationBindingContext,
        controller: BoundModelAttemptController,
        activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    ) -> None:
        if not isinstance(operation_binding_context, AgentRunOperationBindingContext):
            raise TypeError("operation_binding_context must be an AgentRunOperationBindingContext.")
        if not isinstance(controller, BoundModelAttemptController):
            raise TypeError("controller must be a BoundModelAttemptController.")
        self._operation_binding_context = operation_binding_context
        self._controller = controller
        self._activity_active = True
        self._activity_lock = RLock()
        self._activity_owner_thread_id = get_ident()
        self._activity_sink = activity_sink

    @property
    def operation_binding_context(self) -> AgentRunOperationBindingContext:
        return self._operation_binding_context

    @property
    def activity_available(self) -> bool:
        """Report whether this run may publish transient activity to Core."""

        with self._activity_lock:
            return self._activity_active and self._activity_sink is not None

    def read_bounded_conversation_history(self) -> AgentRunConversationHistorySnapshot:
        return self._controller.read_bounded_conversation_history()

    def invoke_bound_model_inference(
        self,
        payload: Any,
        *,
        conversation_history_handles: tuple[str, ...] = (),
        conversation_history_groups: tuple[tuple[int, int], ...] = (),
    ) -> BoundModelInferenceInvocationResult:
        return self._controller.invoke(
            payload,
            conversation_history_handles=conversation_history_handles,
            conversation_history_groups=conversation_history_groups,
        )

    def emit_activity(self, kind: str, payload: Mapping[str, Any]) -> None:
        if kind not in {
            "status",
            "reasoning_summary",
            "tool_started",
            "tool_progress",
            "tool_completed",
            "tool_failed",
        }:
            raise AgentRunContextUnavailable("Agent activity is unavailable.") from None
        with self._activity_lock:
            sink = self._activity_sink
            if (
                not self._activity_active
                or get_ident() != self._activity_owner_thread_id
                or sink is None
            ):
                raise AgentRunContextUnavailable("Agent activity is unavailable.") from None
        sink(kind, payload)

    def _freeze_and_revoke(self) -> BoundModelControllerSnapshot:
        with self._activity_lock:
            self._activity_active = False
            self._activity_sink = None
        return self._controller.freeze_and_revoke()


def unavailable_attempt_result() -> AgentRunBoundModelAttemptResult:
    unavailable = BoundModelInferenceInvocationResult(
        invocation_state="unavailable",
        invocation_reason=BOUND_MODEL_UNAVAILABLE_REASON,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
        trace_state="failed",
        trace_reason=BOUND_MODEL_UNAVAILABLE_REASON,
        trace_event_id=None,
        trace_event_sequence=None,
    )
    return AgentRunBoundModelAttemptResult(
        attempt_state="unavailable",
        provider_result=unavailable,
    )


def revoked_host_attempt(_payload: Any) -> AgentRunBoundModelAttemptResult:
    raise AgentRunContextUnavailable(BOUND_MODEL_UNAVAILABLE_REASON) from None


def _protected_input_blocks_are_preserved(
    payload: Any,
    protected_blocks: tuple[Mapping[str, Any], ...],
) -> bool:
    """Bind issued immutable context blocks to one exact outbound request.

    Agent providers retain ownership of framing and layout, so unrelated text
    blocks are permitted. Core only proves that every protected history,
    current-goal, and current-attachment block crosses the boundary exactly
    once, in the issued order, and without a value-equal substituted copy.
    """

    try:
        if not isinstance(payload, Mapping):
            return False
        input_blocks = payload.get("input")
        if (
            not isinstance(input_blocks, tuple | list)
            or not all(isinstance(block, Mapping) for block in input_blocks)
            or len({id(block) for block in protected_blocks}) != len(protected_blocks)
        ):
            return False

        protected_ids = {id(block) for block in protected_blocks}
        positions: dict[int, int] = {}
        for position, block in enumerate(input_blocks):
            block_id = id(block)
            if block_id not in protected_ids:
                continue
            if block_id in positions:
                return False
            positions[block_id] = position
        ordered_positions = tuple(positions.get(id(block)) for block in protected_blocks)
        if any(position is None for position in ordered_positions):
            return False
        if ordered_positions != tuple(sorted(ordered_positions)):
            return False

        unmatched = list(protected_blocks)
        while unmatched:
            representative = unmatched.pop(0)
            expected_count = 1
            remaining: list[Mapping[str, Any]] = []
            for block in unmatched:
                if _blocks_have_equal_values(block, representative):
                    expected_count += 1
                else:
                    remaining.append(block)
            unmatched = remaining
            actual_count = sum(
                _blocks_have_equal_values(block, representative) for block in input_blocks
            )
            if actual_count != expected_count:
                return False
        return True
    except Exception:
        return False


def _blocks_have_equal_values(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
) -> bool:
    try:
        return dict(left) == dict(right)
    except Exception:
        return False
