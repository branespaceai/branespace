"""Production internal worker-host bridge for ADR-123 sequential agent Runs.

The bridge owns only process-local callback custody and transient text-handle
resolution.  Durable authority, Move admission, provider effects, and fresh
currentness remain delegated to the already-bound session/lifecycle adapters.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, suppress
from threading import RLock, get_ident
from typing import Any, final

from branespace.app.runtime.agent_run_worker import AgentRunSequentialWorkerBootstrapSession
from branespace.app.services.agent_runs.sequential.computer_callback import (
    SequentialAgentComputerCallback,
    SequentialComputerDeferredResult,
)
from branespace.app.services.agent_runs.sequential.computer_callback_contracts import (
    SequentialComputerCallbackUnavailable,
)
from branespace.app.services.agent_runs.sequential.host_session_contracts import (
    SequentialAgentHostCallbacksFreezeProof,
    SequentialAgentHostSessionState,
    SequentialAgentWorkerHostSessionUnavailable,
    _create_host_callbacks_freeze_proof,
)
from branespace.app.services.agent_runs.sequential.host_session_execution import (
    _SequentialHostExecutionCoordination,
)
from branespace.app.services.agent_runs.sequential.host_session_values import (
    _callback_terminal_move,
    _generation,
    _image_generation_request,
    _image_generation_result,
    _InitializedSessionPredicate,
    _json_object,
    _MemoryCallback,
    _ModelCallback,
    _MoveLifecycleOwner,
    _PendingFrame,
    _require_handle_ordinals,
    _require_host_collaborators,
    _resolved_model_layout,
    _terminal_move_matches,
    _text_blocks,
    _web_search_request,
    _web_search_result,
)
from branespace.app.services.agent_runs.sequential.lifecycle_types import (
    SequentialMoveLifecycleSnapshot,
    SequentialMoveLifecycleUnavailable,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
)
from branespace.app.services.agent_runs.sequential.memory_callback import (
    SequentialMemoryRecallFailed,
    SequentialMemoryRecallResult,
    SequentialMemoryRecallUnavailable,
)
from branespace.app.services.agent_runs.sequential.model_callback_contracts import (
    SequentialAgentModelCallbackUnavailable,
)
from branespace.app.services.agent_runs.sequential.native_tool_callback import (
    SequentialImageGenerationCallback,
    SequentialNativeToolCallbackUnavailable,
    SequentialWebSearchCallback,
)
from branespace.app.services.agent_runs.sequential.transient_activity import (
    _require_sequential_agent_activity_sink,
    _SequentialAgentActivitySink,
)
from branespace.kernel.domain.agents.sequential_worker_contracts import (
    AgentRunSequentialCallbackError,
    AgentRunSequentialMemoryRecallSizeShadow,
    AgentRunSequentialModelCallbackResult,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState, Run

_UNAVAILABLE_MESSAGE = "sequential agent worker-host session is unavailable."
_OPERATIONS = frozenset(
    {
        "seal_base",
        "seal_transient",
        "skill_catalog",
        "skill_read",
        "emit_activity",
        "memory_recall",
        "model_inference",
        "computer_execution",
        "image_generation",
        "web_search",
    }
)


@final
class SequentialAgentWorkerHostSession(_SequentialHostExecutionCoordination):
    """One Run-affine implementation of the clean worker's host callback ABI."""

    __slots__ = (
        "_authority_scope_digest",
        "_activity_sink",
        "_base_text",
        "_binding_digest",
        "_cancellation_freeze_proof",
        "_cancellation_revoked",
        "_computer_callback",
        "_delivered_frame_count",
        "_durable_callback_attempt_count",
        "_freeze_proof",
        "_frozen",
        "_host_generation_id",
        "_image_generation_callback",
        "_last_fatal_callback",
        "_last_fatal_failure_code",
        "_lifecycle",
        "_lifecycle_snapshot",
        "_lock",
        "_memory_callback",
        "_memory_mode",
        "_memory_move",
        "_memory_recalled",
        "_memory_text",
        "_model_callback",
        "_operation_active",
        "_original_input",
        "_outcome_unknown",
        "_owner_thread_id",
        "_pending_frame",
        "_poisoned",
        "_predicate",
        "_run",
        "_semantic_operation_count",
        "_session_id",
        "_transient_text",
        "_skill_resources",
        "_web_search_callback",
        "_worker_generation_id",
    )

    def __init__(
        self,
        *,
        run: Run,
        session_id: str,
        worker_generation_id: str,
        host_generation_id: str,
        binding_digest: str,
        authority_scope_digest: str,
        memory_mode: str,
        original_input: tuple[str, ...],
        worker_session: AgentRunSequentialWorkerBootstrapSession,
        session_predicate: _InitializedSessionPredicate,
        lifecycle: _MoveLifecycleOwner,
        model_callback: _ModelCallback,
        memory_callback: _MemoryCallback | None,
        computer_callback: SequentialAgentComputerCallback,
        image_generation_callback: SequentialImageGenerationCallback | None = None,
        web_search_callback: SequentialWebSearchCallback | None = None,
        activity_sink: _SequentialAgentActivitySink | None = None,
        skill_resources=None,
    ) -> None:
        _require_host_collaborators(
            run=run,
            session_id=session_id,
            worker_generation_id=worker_generation_id,
            host_generation_id=host_generation_id,
            binding_digest=binding_digest,
            authority_scope_digest=authority_scope_digest,
            memory_mode=memory_mode,
            original_input=original_input,
            session_predicate=session_predicate,
            lifecycle=lifecycle,
            model_callback=model_callback,
            memory_callback=memory_callback,
            computer_callback=computer_callback,
            image_generation_callback=image_generation_callback,
            web_search_callback=web_search_callback,
        )
        try:
            exact_activity_sink = _require_sequential_agent_activity_sink(activity_sink)
        except TypeError:
            raise TypeError(_UNAVAILABLE_MESSAGE) from None

        self._run = run
        self._session_id = session_id
        self._worker_generation_id = worker_generation_id
        self._host_generation_id = host_generation_id
        self._binding_digest = binding_digest
        self._authority_scope_digest = authority_scope_digest
        self._memory_mode = memory_mode
        self._original_input = original_input
        self._predicate = session_predicate
        self._lifecycle = lifecycle
        self._model_callback = model_callback
        self._memory_callback = memory_callback
        self._computer_callback = computer_callback
        self._image_generation_callback = image_generation_callback
        self._web_search_callback = web_search_callback
        self._activity_sink = exact_activity_sink
        self._skill_resources = skill_resources
        self._owner_thread_id = get_ident()
        self._bind_worker_execution(
            job_id=run.job_id,
            run_id=run.id,
            session_id=session_id,
            worker_generation_id=worker_generation_id,
            owner_thread_id=self._owner_thread_id,
            worker_session=worker_session,
        )
        self._lock = RLock()
        self._base_text: tuple[str, ...] | None = None
        self._memory_text: tuple[str, ...] = ()
        self._transient_text: list[str] = []
        self._memory_move: Move | None = None
        self._memory_recalled = False
        self._semantic_operation_count = 0
        self._durable_callback_attempt_count = 0
        self._delivered_frame_count = 0
        self._operation_active: tuple[str, int] | None = None
        self._pending_frame: _PendingFrame | None = None
        self._last_fatal_callback: tuple[str, str] | None = None
        self._last_fatal_failure_code: str | None = None
        self._frozen = False
        self._cancellation_revoked = False
        self._cancellation_freeze_proof: SequentialAgentHostCallbacksFreezeProof | None = None
        self._poisoned = False
        self._outcome_unknown = False
        self._freeze_proof: SequentialAgentHostCallbacksFreezeProof | None = None
        self._lifecycle_snapshot: SequentialMoveLifecycleSnapshot | None = None

    @property
    def host_generation_id(self) -> str:
        return self._host_generation_id

    @property
    def run_id(self) -> str:
        return self._run.id

    @property
    def session_id(self) -> str:
        return self._session_id

    @property
    def worker_generation_id(self) -> str:
        return self._worker_generation_id

    @property
    def last_fatal_callback(self) -> tuple[str, str] | None:
        with self._lock:
            return self._last_fatal_callback

    @property
    def last_fatal_failure_code(self) -> str | None:
        """Return the computer callback's exact known outer classification."""

        with self._lock:
            return self._last_fatal_failure_code

    def seal_base_blocks(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._begin_operation("seal_base", operation_ordinal)
        try:
            value = _json_object(payload)
            if set(value) != {"blocks", "handle_ordinals"}:
                raise ValueError
            texts = _text_blocks(value["blocks"])
            _require_handle_ordinals(value["handle_ordinals"], count=len(texts), start=0)
            with self._lock:
                if self._base_text is not None or texts != self._original_input:
                    raise ValueError
                self._base_text = texts
            return self._finish_success(
                operation="seal_base",
                semantic_ordinal=operation_ordinal,
                role=None,
                durable_ordinal=None,
                requires_durable_currentness=False,
                result={},
            )
        except Exception:
            self._finish_raised_protocol_failure(
                operation="seal_base",
                semantic_ordinal=operation_ordinal,
            )

    def seal_transient_blocks(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._begin_operation("seal_transient", operation_ordinal)
        try:
            value = _json_object(payload)
            if set(value) != {"blocks", "handle_ordinals"}:
                raise ValueError
            texts = _text_blocks(value["blocks"])
            with self._lock:
                start = len(self._transient_text)
                _require_handle_ordinals(
                    value["handle_ordinals"],
                    count=len(texts),
                    start=start,
                )
                self._transient_text.extend(texts)
            return self._finish_success(
                operation="seal_transient",
                semantic_ordinal=operation_ordinal,
                role=None,
                durable_ordinal=None,
                requires_durable_currentness=False,
                result={},
            )
        except Exception:
            self._finish_raised_protocol_failure(
                operation="seal_transient",
                semantic_ordinal=operation_ordinal,
            )

    def skill_catalog(self, *, operation_ordinal, payload):
        return self._read_skill("skill_catalog", operation_ordinal, payload)

    def read_skill_resource(self, *, operation_ordinal, payload):
        return self._read_skill("skill_read", operation_ordinal, payload)

    def _read_skill(self, operation, ordinal, payload):
        self._begin_operation(operation, ordinal)
        try:
            if self._skill_resources is None:
                raise ValueError("Skill resources are unavailable.")
            callback = (
                self._skill_resources.catalog
                if operation == "skill_catalog"
                else self._skill_resources.read
            )
            result = callback(_json_object(payload))
            return self._finish_success(
                operation=operation,
                semantic_ordinal=ordinal,
                role=None,
                durable_ordinal=None,
                requires_durable_currentness=False,
                result=result,
            )
        except Exception:
            self._finish_raised_protocol_failure(operation=operation, semantic_ordinal=ordinal)

    def recall_bound_memory(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._begin_operation("memory_recall", operation_ordinal)
        try:
            if _json_object(payload):
                raise ValueError
            with self._lock:
                if self._memory_mode != "bound" or self._memory_recalled:
                    return self._finish_failure_locked(
                        operation="memory_recall",
                        semantic_ordinal=operation_ordinal,
                        role="memory_recall",
                        reason="protocol_invalid",
                    )
                callback = self._memory_callback
                self._memory_recalled = True
                durable_ordinal = self._next_durable_ordinal_locked()
            assert callback is not None
            try:
                result = callback.recall()
            except SequentialMemoryRecallFailed as exc:
                return self._finish_failure(
                    operation="memory_recall",
                    semantic_ordinal=operation_ordinal,
                    role="memory_recall",
                    reason=exc.reason,
                    durable_ordinal=durable_ordinal,
                    terminal_move=_callback_terminal_move(callback),
                )
            except SequentialMoveOutcomeUnknown:
                return self._finish_failure(
                    operation="memory_recall",
                    semantic_ordinal=operation_ordinal,
                    role="memory_recall",
                    reason="outcome_unknown",
                    outcome_unknown=True,
                    durable_ordinal=durable_ordinal,
                    terminal_move=_callback_terminal_move(callback),
                )
            except SequentialMemoryRecallUnavailable, SequentialMoveLifecycleUnavailable:
                return self._finish_failure(
                    operation="memory_recall",
                    semantic_ordinal=operation_ordinal,
                    role="memory_recall",
                    reason="unavailable",
                    durable_ordinal=durable_ordinal,
                    terminal_move=_callback_terminal_move(callback),
                )
            except Exception:
                return self._finish_failure(
                    operation="memory_recall",
                    semantic_ordinal=operation_ordinal,
                    role="memory_recall",
                    reason="unavailable",
                    durable_ordinal=durable_ordinal,
                    terminal_move=_callback_terminal_move(callback),
                )
            if type(result) is not SequentialMemoryRecallResult:
                return self._finish_failure(
                    operation="memory_recall",
                    semantic_ordinal=operation_ordinal,
                    role="memory_recall",
                    reason="response_invalid",
                    durable_ordinal=durable_ordinal,
                    terminal_move=_callback_terminal_move(callback),
                )
            move = callback.completed_move
            if (
                type(move) is not Move
                or move.run_id != self._run.id
                or move.sequence != durable_ordinal
                or move.move_type != "agent.run.memory_recall.v1"
                or move.state is not MoveState.COMPLETED
            ):
                return self._finish_failure(
                    operation="memory_recall",
                    semantic_ordinal=operation_ordinal,
                    role="memory_recall",
                    reason="response_invalid",
                    durable_ordinal=durable_ordinal,
                    terminal_move=_callback_terminal_move(callback),
                )
            try:
                shadow = AgentRunSequentialMemoryRecallSizeShadow(
                    {
                        "schema_id": "agent.run.sequential.memory_recall_size_shadow.v1",
                        "schema_version": 1,
                        "state": result.state,
                        "items": [
                            {
                                "item_ordinal": item.item_ordinal,
                                "text": item.text,
                                "handle_ordinal": item.item_ordinal,
                            }
                            for item in result.items
                        ],
                    }
                ).payload
            except Exception:
                return self._finish_failure(
                    operation="memory_recall",
                    semantic_ordinal=operation_ordinal,
                    role="memory_recall",
                    reason="response_invalid",
                    durable_ordinal=durable_ordinal,
                    terminal_move=_callback_terminal_move(callback),
                )
            with self._lock:
                self._memory_text = tuple(item.text for item in result.items)
                self._memory_move = move
            return self._finish_success(
                operation="memory_recall",
                semantic_ordinal=operation_ordinal,
                role=SequentialMoveRole.MEMORY_RECALL,
                durable_ordinal=durable_ordinal,
                requires_durable_currentness=True,
                result=shadow,
            )
        except Exception:
            return self._finish_failure(
                operation="memory_recall",
                semantic_ordinal=operation_ordinal,
                role="memory_recall",
                reason="protocol_invalid",
            )

    def invoke_bound_model_inference(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._begin_operation("model_inference", operation_ordinal)
        try:
            value = _json_object(payload)
            if set(value) != {"generation", "layout"}:
                raise ValueError
            with self._lock:
                layout = _resolved_model_layout(
                    value["layout"],
                    base_text=self._base_text,
                    memory_text=self._memory_text,
                    transient_text=tuple(self._transient_text),
                    memory_move=self._memory_move,
                )
            generation = _generation(value["generation"])
        except Exception:
            return self._finish_failure(
                operation="model_inference",
                semantic_ordinal=operation_ordinal,
                role="model_inference",
                reason="protocol_invalid",
            )
        with self._lock:
            durable_ordinal = self._next_durable_ordinal_locked()
        try:
            returned = self._model_callback.invoke(layout=layout, generation=generation)
        except SequentialAgentModelCallbackUnavailable as exc:
            return self._finish_failure(
                operation="model_inference",
                semantic_ordinal=operation_ordinal,
                role="model_inference",
                reason=exc.reason_code,
                durable_ordinal=durable_ordinal,
                terminal_move=_callback_terminal_move(self._model_callback),
            )
        except SequentialMoveOutcomeUnknown:
            return self._finish_failure(
                operation="model_inference",
                semantic_ordinal=operation_ordinal,
                role="model_inference",
                reason="outcome_unknown",
                outcome_unknown=True,
                durable_ordinal=durable_ordinal,
                terminal_move=_callback_terminal_move(self._model_callback),
            )
        except Exception:
            return self._finish_failure(
                operation="model_inference",
                semantic_ordinal=operation_ordinal,
                role="model_inference",
                reason="unavailable",
                durable_ordinal=durable_ordinal,
                terminal_move=_callback_terminal_move(self._model_callback),
            )
        try:
            result = AgentRunSequentialModelCallbackResult(returned).payload
        except Exception:
            return self._finish_failure(
                operation="model_inference",
                semantic_ordinal=operation_ordinal,
                role="model_inference",
                reason="response_invalid",
                durable_ordinal=durable_ordinal,
                terminal_move=_callback_terminal_move(self._model_callback),
            )
        terminal_move = _callback_terminal_move(self._model_callback)
        if not _terminal_move_matches(
            terminal_move,
            run_id=self._run.id,
            role=SequentialMoveRole.MODEL_INFERENCE,
            durable_ordinal=durable_ordinal,
        ):
            return self._finish_failure(
                operation="model_inference",
                semantic_ordinal=operation_ordinal,
                role="model_inference",
                reason="response_invalid",
                durable_ordinal=durable_ordinal,
                terminal_move=terminal_move,
            )
        return self._finish_success(
            operation="model_inference",
            semantic_ordinal=operation_ordinal,
            role=SequentialMoveRole.MODEL_INFERENCE,
            durable_ordinal=durable_ordinal,
            requires_durable_currentness=True,
            result=result,
        )

    def execute_bound_computer(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> SequentialComputerDeferredResult | Mapping[str, Any]:
        """Admit one exact Run-delegated computer callback and retain its output."""

        self._begin_operation("computer_execution", operation_ordinal)
        try:
            value = _json_object(payload)
            if set(value) != {"request"} or type(value["request"]) is not dict:
                raise ValueError
        except Exception:
            return self._finish_failure(
                operation="computer_execution",
                semantic_ordinal=operation_ordinal,
                role="computer_execution",
                reason="protocol_invalid",
                failure_code="computer_admission_invalid",
            )
        with self._lock:
            durable_ordinal = self._next_durable_ordinal_locked()
        callback = self._computer_callback
        try:
            result = callback.invoke(
                value["request"],
                callback_ordinal=durable_ordinal,
            )
        except SequentialComputerCallbackUnavailable as exc:
            return self._finish_failure(
                operation="computer_execution",
                semantic_ordinal=operation_ordinal,
                role="computer_execution",
                reason=exc.reason_code,
                failure_code=exc.failure_code,
                durable_ordinal=durable_ordinal,
                terminal_move=_callback_terminal_move(callback),
            )
        except SequentialMoveOutcomeUnknown:
            return self._finish_failure(
                operation="computer_execution",
                semantic_ordinal=operation_ordinal,
                role="computer_execution",
                reason="outcome_unknown",
                outcome_unknown=True,
                durable_ordinal=durable_ordinal,
                terminal_move=_callback_terminal_move(callback),
            )
        except SequentialMoveLifecycleUnavailable:
            return self._finish_failure(
                operation="computer_execution",
                semantic_ordinal=operation_ordinal,
                role="computer_execution",
                reason="unavailable",
                failure_code="binding_or_authority_changed",
                durable_ordinal=durable_ordinal,
                terminal_move=_callback_terminal_move(callback),
            )
        except Exception:
            return self._finish_failure(
                operation="computer_execution",
                semantic_ordinal=operation_ordinal,
                role="computer_execution",
                reason="outcome_unknown",
                outcome_unknown=True,
                durable_ordinal=durable_ordinal,
                terminal_move=_callback_terminal_move(callback),
            )
        terminal_move = _callback_terminal_move(callback)
        if (
            type(result) is not SequentialComputerDeferredResult
            or type(terminal_move) is not Move
            or terminal_move.run_id != self._run.id
            or terminal_move.sequence != durable_ordinal
            or terminal_move.move_type != SequentialMoveRole.COMPUTER_EXECUTION.move_type
            or terminal_move.state is not MoveState.COMPLETED
        ):
            return self._finish_failure(
                operation="computer_execution",
                semantic_ordinal=operation_ordinal,
                role="computer_execution",
                reason="outcome_unknown",
                outcome_unknown=True,
                durable_ordinal=durable_ordinal,
                terminal_move=terminal_move,
            )
        return self._finish_computer_success(
            semantic_ordinal=operation_ordinal,
            durable_ordinal=durable_ordinal,
            result=result,
        )

    def generate_bound_image(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        """Invoke the one optional sealed image-generation role."""

        self._begin_operation("image_generation", operation_ordinal)
        try:
            prompt, display_name = _image_generation_request(payload)
        except Exception:
            return self._finish_failure(
                operation="image_generation",
                semantic_ordinal=operation_ordinal,
                role="image_generation",
                reason="protocol_invalid",
            )
        callback = self._image_generation_callback
        return self._invoke_native_tool_callback(
            operation_ordinal=operation_ordinal,
            role=SequentialMoveRole.IMAGE_GENERATION,
            callback=callback,
            invoke=(
                None
                if callback is None
                else lambda: callback.invoke(prompt=prompt, display_name=display_name)
            ),
            validate=lambda returned: _image_generation_result(
                returned,
                expected_display_name=display_name,
            ),
        )

    def search_bound_web(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        """Invoke the one optional sealed Web-search role."""

        self._begin_operation("web_search", operation_ordinal)
        try:
            query = _web_search_request(payload)
        except Exception:
            return self._finish_failure(
                operation="web_search",
                semantic_ordinal=operation_ordinal,
                role="web_search",
                reason="protocol_invalid",
            )
        callback = self._web_search_callback
        return self._invoke_native_tool_callback(
            operation_ordinal=operation_ordinal,
            role=SequentialMoveRole.WEB_SEARCH,
            callback=callback,
            invoke=None if callback is None else lambda: callback.invoke(query=query),
            validate=_web_search_result,
        )

    def _invoke_native_tool_callback(
        self,
        *,
        operation_ordinal: int,
        role: SequentialMoveRole,
        callback: SequentialImageGenerationCallback | SequentialWebSearchCallback | None,
        invoke: Callable[[], Mapping[str, Any]] | None,
        validate: Callable[[Mapping[str, Any]], dict[str, Any]],
    ) -> Mapping[str, Any]:
        operation = role.value
        with self._lock:
            if callback is None or invoke is None:
                return self._finish_failure_locked(
                    operation=operation,
                    semantic_ordinal=operation_ordinal,
                    role=operation,
                    reason="unavailable",
                )
            durable_ordinal = self._next_durable_ordinal_locked()
        try:
            returned = invoke()
        except SequentialMoveOutcomeUnknown:
            return self._finish_failure(
                operation=operation,
                semantic_ordinal=operation_ordinal,
                role=operation,
                reason="outcome_unknown",
                outcome_unknown=True,
                durable_ordinal=durable_ordinal,
                terminal_move=_callback_terminal_move(callback),
            )
        except SequentialNativeToolCallbackUnavailable as exc:
            outcome_unknown = exc.reason_code == "outcome_unknown"
            return self._finish_failure(
                operation=operation,
                semantic_ordinal=operation_ordinal,
                role=operation,
                reason=exc.reason_code,
                outcome_unknown=outcome_unknown,
                durable_ordinal=durable_ordinal,
                terminal_move=_callback_terminal_move(callback),
            )
        except SequentialMoveLifecycleUnavailable:
            return self._finish_failure(
                operation=operation,
                semantic_ordinal=operation_ordinal,
                role=operation,
                reason="unavailable",
                durable_ordinal=durable_ordinal,
                terminal_move=_callback_terminal_move(callback),
            )
        except Exception:
            return self._finish_failure(
                operation=operation,
                semantic_ordinal=operation_ordinal,
                role=operation,
                reason="outcome_unknown",
                outcome_unknown=True,
                durable_ordinal=durable_ordinal,
                terminal_move=_callback_terminal_move(callback),
            )
        terminal_move = _callback_terminal_move(callback)
        if not _terminal_move_matches(
            terminal_move,
            run_id=self._run.id,
            role=role,
            durable_ordinal=durable_ordinal,
        ):
            return self._finish_failure(
                operation=operation,
                semantic_ordinal=operation_ordinal,
                role=operation,
                reason="outcome_unknown",
                outcome_unknown=True,
                durable_ordinal=durable_ordinal,
                terminal_move=terminal_move,
            )
        try:
            result = validate(returned)
        except Exception:
            return self._finish_failure(
                operation=operation,
                semantic_ordinal=operation_ordinal,
                role=operation,
                reason="response_invalid",
                durable_ordinal=durable_ordinal,
                terminal_move=terminal_move,
            )
        if terminal_move.state is not MoveState.COMPLETED:
            return self._finish_failure(
                operation=operation,
                semantic_ordinal=operation_ordinal,
                role=operation,
                reason="response_invalid",
                durable_ordinal=durable_ordinal,
                terminal_move=terminal_move,
            )
        return self._finish_success(
            operation=operation,
            semantic_ordinal=operation_ordinal,
            role=role,
            durable_ordinal=durable_ordinal,
            requires_durable_currentness=True,
            result=result,
        )

    def emit_activity(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        """Forward one already-admitted transient item without affecting the Run."""

        self._begin_operation("emit_activity", operation_ordinal)
        try:
            value = _json_object(payload)
            if set(value) != {"kind", "payload"} or type(value["payload"]) is not dict:
                raise ValueError
            kind = value["kind"]
            activity_payload = value["payload"]
            expected_fields = {
                "status": {"message"},
                "reasoning_summary": {"summary"},
                "tool_started": {"tool_name", "summary"},
                "tool_progress": {"tool_name", "summary"},
                "tool_completed": {"tool_name", "summary"},
                "tool_failed": {"tool_name", "summary"},
            }.get(kind)
            if expected_fields is None or set(activity_payload) != expected_fields:
                raise ValueError
            if any(
                type(activity_payload[field]) is not str or not activity_payload[field].strip()
                for field in expected_fields
            ):
                raise ValueError
        except Exception:
            self._finish_raised_protocol_failure(
                operation="emit_activity",
                semantic_ordinal=operation_ordinal,
            )
        sink = self._activity_sink
        if sink is not None:
            with suppress(BaseException):
                sink.emit(kind, activity_payload)
        return self._finish_success(
            operation="emit_activity",
            semantic_ordinal=operation_ordinal,
            role=None,
            durable_ordinal=None,
            requires_durable_currentness=False,
            result={},
        )

    def callback_delivery_window(
        self,
        *,
        operation: str,
        operation_ordinal: int,
    ) -> AbstractContextManager[bool]:
        """Hold cancellation exclusion through the pump's exact frame enqueue."""

        @contextmanager
        def window() -> Iterator[bool]:
            with self._lock:
                pending = self._pending_frame
                if (
                    operation not in _OPERATIONS
                    or type(operation_ordinal) is not int
                    or pending is None
                    or pending.operation != operation
                    or pending.semantic_ordinal != operation_ordinal
                ):
                    self._poison_locked(outcome_unknown=False)
                    raise _unavailable()
                current = not self._cancellation_revoked and not self._frozen
                if current and pending.requires_durable_currentness:
                    if pending.role is None or pending.durable_ordinal is None:
                        self._poison_locked(outcome_unknown=True)
                        raise _unavailable()
                    try:
                        current = self._predicate.frame_delivery_is_current(
                            role=pending.role,
                            callback_ordinal=pending.durable_ordinal,
                        )
                    except Exception:
                        self._poison_locked(outcome_unknown=True)
                        raise _unavailable() from None
                    if type(current) is not bool:
                        self._poison_locked(outcome_unknown=True)
                        raise _unavailable()
                send_failed = False
                try:
                    yield current
                except BaseException:
                    send_failed = True
                    self._poison_locked(outcome_unknown=current)
                    raise
                finally:
                    self._pending_frame = None
                    if current and not send_failed:
                        self._delivered_frame_count += 1
                    if not current or pending.fatal:
                        self._frozen = True

        return window()

    def cancellation_delivery_window(self) -> AbstractContextManager[None]:
        """Expose the same short RLock used by every frame-delivery decision."""

        @contextmanager
        def window() -> Iterator[None]:
            with self._lock:
                yield None

        return window()

    def revoke_callbacks_for_cancellation(
        self,
        *,
        active_computer_operation_id: str | None = None,
    ) -> None:
        """Thread-safe local revocation after the durable delegation CAS wins."""

        with self._lock:
            if not self._cancellation_revoked:
                self._cancellation_revoked = True
                self._frozen = True
                try:
                    self._lifecycle.revoke_for_cancellation()
                except Exception:
                    self._outcome_unknown = True
                callback = self._memory_callback
                if callback is not None:
                    with suppress(BaseException):
                        callback.retire_for_host_freeze()
                for native_callback in (
                    self._image_generation_callback,
                    self._web_search_callback,
                ):
                    if native_callback is not None:
                        with suppress(BaseException):
                            native_callback.freeze()
                self._clear_content_locked()
            if active_computer_operation_id is not None:
                with suppress(BaseException):
                    self._computer_callback.request_active_operation_cancellation(
                        operation_id=active_computer_operation_id,
                    )

    def cancellation_freeze_proof(self) -> SequentialAgentHostCallbacksFreezeProof | None:
        """Mint a thread-safe freeze proof once cancellation custody is quiescent."""

        with self._lock:
            if self._cancellation_freeze_proof is not None:
                return self._cancellation_freeze_proof
            if not self._cancellation_revoked or self._operation_active is not None:
                return None
            proof = _create_host_callbacks_freeze_proof(host_session=self)
            self._cancellation_freeze_proof = proof
            return proof

    def freeze_callbacks(self) -> SequentialAgentHostCallbacksFreezeProof:
        """Freeze all callbacks and return one guarded content-free affinity proof."""

        with self._lock:
            if self._freeze_proof is not None:
                return self._freeze_proof
            if get_ident() != self._owner_thread_id or self._operation_active is not None:
                self._poison_locked(outcome_unknown=True)
                raise _unavailable()
            if self._pending_frame is not None:
                self._poison_locked(outcome_unknown=True)
                raise _unavailable()
            self._frozen = True
            try:
                self._predicate.freeze()
                self._model_callback.freeze()
                self._computer_callback.freeze()
                image_generation_callback = self._image_generation_callback
                if image_generation_callback is not None:
                    image_generation_callback.freeze()
                web_search_callback = self._web_search_callback
                if web_search_callback is not None:
                    web_search_callback.freeze()
                callback = self._memory_callback
                if callback is not None:
                    callback.retire_for_host_freeze()
                snapshot = self._lifecycle.freeze()
                if type(snapshot) is not SequentialMoveLifecycleSnapshot:
                    raise RuntimeError
                proof = _create_host_callbacks_freeze_proof(host_session=self)
            except Exception:
                self._poison_locked(outcome_unknown=True)
                self._clear_content_locked()
                raise _unavailable() from None
            self._lifecycle_snapshot = snapshot
            self._freeze_proof = proof
            self._clear_content_locked()
            return proof

    def freeze(self) -> SequentialMoveLifecycleSnapshot:
        """Implement the terminalizer's lifecycle-freezer seam idempotently."""

        self.freeze_callbacks()
        with self._lock:
            snapshot = self._lifecycle_snapshot
            if type(snapshot) is not SequentialMoveLifecycleSnapshot:
                raise _unavailable()
            return snapshot

    def relevant_effect_outcomes_are_known(self) -> bool:
        with self._lock:
            return self._operation_active is None and not self._outcome_unknown

    def prior_effect_or_commit_uncertainty_recorded(self) -> bool:
        """Report only already-recorded uncertainty, not a live owned effect."""

        with self._lock:
            return self._outcome_unknown

    def state_snapshot(self) -> SequentialAgentHostSessionState:
        with self._lock:
            return SequentialAgentHostSessionState(
                semantic_operation_count=self._semantic_operation_count,
                durable_callback_attempt_count=self._durable_callback_attempt_count,
                delivered_frame_count=self._delivered_frame_count,
                base_handle_count=0 if self._base_text is None else len(self._base_text),
                memory_handle_count=len(self._memory_text),
                transient_handle_count=len(self._transient_text),
                memory_recalled=self._memory_recalled,
                operation_active=self._operation_active is not None,
                frame_pending=self._pending_frame is not None,
                frozen=self._frozen,
                cancellation_revoked=self._cancellation_revoked,
                poisoned=self._poisoned,
                outcome_unknown=self._outcome_unknown,
            )

    def _begin_operation(self, operation: str, semantic_ordinal: int) -> None:
        with self._lock:
            if (
                get_ident() != self._owner_thread_id
                or operation not in _OPERATIONS
                or type(semantic_ordinal) is not int
                or semantic_ordinal != self._semantic_operation_count + 1
                or self._frozen
                or self._poisoned
                or self._operation_active is not None
                or self._pending_frame is not None
            ):
                self._poison_locked(outcome_unknown=self._operation_active is not None)
                raise _unavailable()
            self._semantic_operation_count = semantic_ordinal
            self._operation_active = (operation, semantic_ordinal)

    def _next_durable_ordinal_locked(self) -> int:
        self._durable_callback_attempt_count += 1
        return self._durable_callback_attempt_count

    def _finish_success(
        self,
        *,
        operation: str,
        semantic_ordinal: int,
        role: SequentialMoveRole | None,
        durable_ordinal: int | None,
        requires_durable_currentness: bool,
        result: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        with self._lock:
            self._require_active_locked(operation, semantic_ordinal)
            self._operation_active = None
            self._pending_frame = _PendingFrame(
                operation=operation,
                semantic_ordinal=semantic_ordinal,
                role=role,
                durable_ordinal=durable_ordinal,
                requires_durable_currentness=requires_durable_currentness,
                fatal=False,
            )
            return result

    def _finish_computer_success(
        self,
        *,
        semantic_ordinal: int,
        durable_ordinal: int,
        result: SequentialComputerDeferredResult,
    ) -> SequentialComputerDeferredResult:
        with self._lock:
            self._require_active_locked("computer_execution", semantic_ordinal)
            self._operation_active = None
            self._pending_frame = _PendingFrame(
                operation="computer_execution",
                semantic_ordinal=semantic_ordinal,
                role=SequentialMoveRole.COMPUTER_EXECUTION,
                durable_ordinal=durable_ordinal,
                requires_durable_currentness=True,
                fatal=False,
            )
            return result

    def _finish_failure(
        self,
        *,
        operation: str,
        semantic_ordinal: int,
        role: str,
        reason: str,
        outcome_unknown: bool = False,
        failure_code: str | None = None,
        durable_ordinal: int | None = None,
        terminal_move: Move | None = None,
    ) -> Mapping[str, Any]:
        with self._lock:
            return self._finish_failure_locked(
                operation=operation,
                semantic_ordinal=semantic_ordinal,
                role=role,
                reason=reason,
                outcome_unknown=outcome_unknown,
                failure_code=failure_code,
                durable_ordinal=durable_ordinal,
                terminal_move=terminal_move,
            )

    def _finish_failure_locked(
        self,
        *,
        operation: str,
        semantic_ordinal: int,
        role: str,
        reason: str,
        outcome_unknown: bool = False,
        failure_code: str | None = None,
        durable_ordinal: int | None = None,
        terminal_move: Move | None = None,
    ) -> Mapping[str, Any]:
        self._require_active_locked(operation, semantic_ordinal)
        error = AgentRunSequentialCallbackError(
            {
                "schema_id": "agent.run.sequential.callback_error.v1",
                "schema_version": 1,
                "role": role,
                "reason": reason,
            }
        ).payload
        self._operation_active = None
        self._poisoned = True
        self._outcome_unknown = self._outcome_unknown or outcome_unknown
        if self._last_fatal_callback is None:
            self._last_fatal_callback = (role, reason)
            self._last_fatal_failure_code = failure_code
        callback_role = SequentialMoveRole(role)
        durable_terminal = _terminal_move_matches(
            terminal_move,
            run_id=self._run.id,
            role=callback_role,
            durable_ordinal=durable_ordinal,
        )
        self._pending_frame = _PendingFrame(
            operation=operation,
            semantic_ordinal=semantic_ordinal,
            role=callback_role if durable_terminal else None,
            durable_ordinal=durable_ordinal if durable_terminal else None,
            requires_durable_currentness=durable_terminal,
            fatal=True,
        )
        return error

    def _finish_raised_protocol_failure(
        self,
        *,
        operation: str,
        semantic_ordinal: int,
    ) -> None:
        with self._lock:
            self._operation_active = None
            self._poison_locked(outcome_unknown=False)
        raise _unavailable()

    def _require_active_locked(self, operation: str, semantic_ordinal: int) -> None:
        if self._operation_active != (operation, semantic_ordinal):
            self._poison_locked(outcome_unknown=True)
            raise _unavailable()

    def _poison_locked(self, *, outcome_unknown: bool) -> None:
        self._frozen = True
        self._poisoned = True
        self._outcome_unknown = self._outcome_unknown or outcome_unknown

    def _clear_content_locked(self) -> None:
        self._activity_sink = None
        self._original_input = ()
        self._base_text = None
        self._memory_text = ()
        self._transient_text.clear()
        self._skill_resources = None
        self._memory_move = None

    def __repr__(self) -> str:
        return "<sequential agent worker-host session>"


def _unavailable() -> SequentialAgentWorkerHostSessionUnavailable:
    return SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE_MESSAGE)


__all__: tuple[str, ...] = ()
