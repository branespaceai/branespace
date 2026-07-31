from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import RLock, get_ident
from typing import Any

from branespace.app.services.models.inference.dtos import BoundModelInferenceInvocationResult
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS,
    AGENT_RUN_EXECUTION_PROFILE,
)

_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
BOUND_MODEL_UNAVAILABLE_REASON = "bound model inference unavailable."


class AgentRunContextUnavailable(RuntimeError):
    """Raised when an agent-run operation callback is outside its active scope."""


@dataclass(frozen=True, slots=True)
class AgentRunOperationBindingContext:
    schema_version: int
    execution_profile: str
    binding_digest: str

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("schema_version is unsupported.")
        if self.execution_profile != AGENT_RUN_EXECUTION_PROFILE:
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
class BoundModelControllerSnapshot:
    callback_attempt_count: int
    cardinality_violated: bool
    attempt: AgentRunBoundModelAttemptResult | None


class BoundModelAttemptController:
    """Owns the one thread-affine bound-model attempt for one agent handler call."""

    __slots__ = (
        "_active",
        "_attempt",
        "_attempt_count",
        "_cardinality_violated",
        "_frozen_snapshot",
        "_host_attempt",
        "_in_flight",
        "_lock",
        "_owner_thread_id",
    )

    def __init__(
        self,
        host_attempt: Callable[[Any], AgentRunBoundModelAttemptResult],
    ) -> None:
        if not callable(host_attempt):
            raise TypeError("host_attempt must be callable.")
        self._active = True
        self._attempt: AgentRunBoundModelAttemptResult | None = None
        self._attempt_count = 0
        self._cardinality_violated = False
        self._frozen_snapshot: BoundModelControllerSnapshot | None = None
        self._host_attempt = host_attempt
        self._in_flight = False
        self._lock = RLock()
        self._owner_thread_id = get_ident()

    def invoke(self, payload: Any) -> BoundModelInferenceInvocationResult:
        with self._lock:
            if not self._active:
                raise AgentRunContextUnavailable(BOUND_MODEL_UNAVAILABLE_REASON) from None
            if (
                self._cardinality_violated
                or get_ident() != self._owner_thread_id
                or self._in_flight
                or self._attempt_count >= AGENT_RUN_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS
            ):
                self._cardinality_violated = True
                raise AgentRunContextUnavailable(BOUND_MODEL_UNAVAILABLE_REASON) from None
            self._attempt_count += 1
            self._in_flight = True

        try:
            try:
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
                self._host_attempt = revoked_host_attempt
                self._frozen_snapshot = BoundModelControllerSnapshot(
                    callback_attempt_count=self._attempt_count,
                    cardinality_violated=self._cardinality_violated,
                    attempt=self._attempt,
                )
            return self._frozen_snapshot


class AgentRunProviderInvocationContext:
    __slots__ = ("_controller", "_operation_binding_context")

    def __init__(
        self,
        *,
        operation_binding_context: AgentRunOperationBindingContext,
        controller: BoundModelAttemptController,
    ) -> None:
        if not isinstance(operation_binding_context, AgentRunOperationBindingContext):
            raise TypeError("operation_binding_context must be an AgentRunOperationBindingContext.")
        if not isinstance(controller, BoundModelAttemptController):
            raise TypeError("controller must be a BoundModelAttemptController.")
        self._operation_binding_context = operation_binding_context
        self._controller = controller

    @property
    def operation_binding_context(self) -> AgentRunOperationBindingContext:
        return self._operation_binding_context

    def invoke_bound_model_inference(self, payload: Any) -> BoundModelInferenceInvocationResult:
        return self._controller.invoke(payload)

    def _freeze_and_revoke(self) -> BoundModelControllerSnapshot:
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
