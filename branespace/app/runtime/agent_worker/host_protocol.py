"""Closed parent-side operation protocol for one sequential agent worker."""

from __future__ import annotations

import socket
import time
import unicodedata
from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import Any, Protocol

from branespace.app.runtime.agent_worker.protocol import (
    _AgentRunSequentialWorkerIdentity,
)
from branespace.app.runtime.agent_worker.semantic_protocol import (
    _FUNCTION_TOOL_OPERATIONS,
    _SEMANTIC_ENQUEUE_MAX_WAIT_NS,
    _TOOL_MODEL_OPERATIONS,
    AgentRunSequentialWorkerSemanticInput,
    _AgentRunSequentialWorkerOperationRequest,
    _AgentRunSequentialWorkerOperationResult,
    _AgentRunSequentialWorkerSemanticAffinity,
)
from branespace.app.services.agents.tools.execution.protocol import (
    OPERATION_CALLBACKS,
    FunctionToolProtocolState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialCallbackError,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    validate_computer_execution_response_payload,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition import (
    COMPUTER_ARTIFACT_CALLBACK_ERROR_SCHEMA_ID,
    AgentComputerArtifactRequest,
    ComputerArtifactAcquisitionResult,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_MAX_CONTENT_BYTES,
    IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES,
    IMAGE_GENERATE_MAX_PROMPT_CHARACTERS,
    IMAGE_GENERATE_MAX_PROMPT_UTF8_BYTES,
    IMAGE_GENERATE_MEDIA_TYPES,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_MAX_ANSWER_CHARACTERS,
    WEB_SEARCH_MAX_ANSWER_UTF8_BYTES,
    WEB_SEARCH_MAX_QUERY_CHARACTERS,
    WEB_SEARCH_MAX_QUERY_UTF8_BYTES,
    WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS,
    WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES,
    WEB_SEARCH_MAX_SOURCE_URL_BYTES,
    normalize_web_search_source_url,
)

__all__: tuple[str, ...] = ()

_NATIVE_TOOL_EXECUTION_PROFILES = frozenset(
    {
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    }
)


class _AgentRunSequentialWorkerDeferredResult(Protocol):
    """Process-local custody whose JSON result exists only at delivery."""

    def materialize_for_callback_delivery(self) -> Mapping[str, Any]: ...


class _HostCallbackStopped(RuntimeError):
    """The host stopped this worker before authorizing its requested action."""


class _AgentRunSequentialWorkerCallbackDeliveryWindow(Protocol):
    """Shared cancellation linearizer held through one exact IPC enqueue."""

    def __enter__(self) -> bool: ...

    def __exit__(
        self,
        exception_type: Any,
        exception: Any,
        traceback: Any,
    ) -> bool | None: ...


class _AgentRunSequentialWorkerHostCallbacks(Protocol):
    def seal_base_blocks(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    def seal_transient_blocks(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    def recall_bound_memory(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    def invoke_bound_model_inference(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    def execute_bound_computer(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any] | _AgentRunSequentialWorkerDeferredResult: ...

    def generate_bound_image(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    def search_bound_web(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    def emit_activity(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    def callback_delivery_window(
        self,
        *,
        operation: str,
        operation_ordinal: int,
    ) -> _AgentRunSequentialWorkerCallbackDeliveryWindow:
        """Confirm final DB currentness while holding cancellation exclusion."""
        ...


class _AgentRunSequentialWorkerOperationState:
    __slots__ = (
        "base_count",
        "computer_count",
        "memory_count",
        "memory_recalled",
        "transient_count",
        "function_tools",
        "history_count",
    )

    def __init__(self) -> None:
        self.base_count: int | None = None
        self.computer_count = 0
        self.memory_count: int | None = None
        self.memory_recalled = False
        self.transient_count = 0
        self.function_tools: FunctionToolProtocolState | None = None
        self.history_count = 0


def _dispatch_host_operation(
    host_callbacks: _AgentRunSequentialWorkerHostCallbacks,
    request: _AgentRunSequentialWorkerOperationRequest,
    *,
    run_id: str | None = None,
) -> _AgentRunSequentialWorkerOperationResult | _AgentRunSequentialWorkerDeferredResult:
    if type(request) is not _AgentRunSequentialWorkerOperationRequest:
        raise ValueError("sequential agent worker operation is invalid.")
    if request.operation == "computer_artifact_acquisition":
        callback = getattr(host_callbacks, "acquire_computer_artifact", None)
        if not callable(callback):
            return _failed_operation_result(request, reason="unavailable")
        # The host owns exact settlement. An exception cannot become an ordinary
        # denial or a retryable result after acquisition or disclosure may start.
        returned = callback(operation_ordinal=request.operation_ordinal, payload=request.payload)
        return _AgentRunSequentialWorkerOperationResult(
            operation=request.operation,
            operation_ordinal=request.operation_ordinal,
            state="failed"
            if returned.get("schema_id") == COMPUTER_ARTIFACT_CALLBACK_ERROR_SCHEMA_ID
            else "succeeded",
            result=returned,
        )
    if request.operation == "computer_execution":
        callback = getattr(host_callbacks, "execute_bound_computer", None)
        if not callable(callback):
            return _failed_operation_result(request, reason="unavailable")
        try:
            returned = callback(
                operation_ordinal=request.operation_ordinal,
                payload=request.payload,
            )
        except _HostCallbackStopped:
            raise
        except Exception as error:
            _report_host_callback_failure(request, run_id, error)
            return _failed_operation_result(request, reason="unavailable")
        if type(returned) is _AgentRunSequentialWorkerOperationResult:
            raise ValueError("sequential agent worker computer callback bypassed custody.")
        if isinstance(returned, Mapping):
            compatible = to_json_compatible(returned)
            try:
                failure = AgentRunSequentialCallbackError(compatible).payload
            except TypeError, ValueError:
                raise ValueError(
                    "sequential agent worker computer callback result is invalid."
                ) from None
            if failure["role"] != "computer_execution":
                raise ValueError("sequential agent worker computer callback role drifted.")
            return _AgentRunSequentialWorkerOperationResult(
                operation=request.operation,
                operation_ordinal=request.operation_ordinal,
                state="failed",
                result=failure,
            )
        return returned
    if request.operation in _FUNCTION_TOOL_OPERATIONS:
        callback = getattr(
            host_callbacks,
            {
                "tool_use": "invoke_bound_tool",
                "tool_model_inference": "invoke_bound_tool_model_inference",
                "tool_model_composed_inference": "invoke_bound_composed_tool_model_inference",
                "tool_model_instruction_inference": "invoke_bound_instruction_tool_model_inference",
            }[request.operation],
            None,
        )
        if not callable(callback):
            return _failed_operation_result(request, reason="unavailable")
        # Let integrity/uncertainty failures terminate the session. Never turn an
        # exception after a possible tool effect into an ordinary failed frame.
        returned = callback(operation_ordinal=request.operation_ordinal, payload=request.payload)
        if not isinstance(returned, Mapping):
            if request.operation == "tool_use":
                raise ValueError("sequential agent worker tool result is invalid.")
            return returned
        return _AgentRunSequentialWorkerOperationResult(
            operation=request.operation,
            operation_ordinal=request.operation_ordinal,
            state="failed"
            if returned.get("schema_id") == "agent.run.sequential.callback_error.v2"
            else "succeeded",
            result=returned,
        )
    callback_name = {
        "emit_activity": "emit_activity",
        "image_generation": "generate_bound_image",
        "memory_recall": "recall_bound_memory",
        "model_inference": "invoke_bound_model_inference",
        "seal_base": "seal_base_blocks",
        "seal_transient": "seal_transient_blocks",
        "skill_catalog": "skill_catalog",
        "skill_read": "read_skill_resource",
        "web_search": "search_bound_web",
    }.get(request.operation)
    if callback_name is None:
        raise ValueError("sequential agent worker operation is invalid.")
    callback = getattr(host_callbacks, callback_name, None)
    if request.operation == "emit_activity":
        if callable(callback):
            with suppress(Exception):
                callback(
                    operation_ordinal=request.operation_ordinal,
                    payload=request.payload,
                )
        return _AgentRunSequentialWorkerOperationResult(
            operation=request.operation,
            operation_ordinal=request.operation_ordinal,
            state="succeeded",
            result={},
        )
    if not callable(callback):
        return _failed_operation_result(request, reason="unavailable")
    try:
        returned = callback(
            operation_ordinal=request.operation_ordinal,
            payload=request.payload,
        )
        compatible = to_json_compatible(returned)
    except Exception as error:
        _report_host_callback_failure(request, run_id, error)
        return _failed_operation_result(request, reason="unavailable")
    if type(compatible) is not dict:
        return _failed_operation_result(request, reason="response_invalid")
    state = (
        "failed"
        if compatible.get("schema_id") == "agent.run.sequential.callback_error.v1"
        else "succeeded"
    )
    try:
        return _AgentRunSequentialWorkerOperationResult(
            operation=request.operation,
            operation_ordinal=request.operation_ordinal,
            state=state,
            result=compatible,
        )
    except TypeError, ValueError:
        return _failed_operation_result(request, reason="response_invalid")


def _report_host_callback_failure(request, run_id, error):
    # Diagnostics must not change callback classification or custody settlement.
    with suppress(BaseException):
        from branespace.app.runtime.agent_worker.diagnostics import report_host_failure

        report_host_failure(run_id=run_id, error=error, worker_operation=request.operation)


def _send_callback_result_in_delivery_window(
    *,
    control: socket.socket,
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity,
    host_callbacks: _AgentRunSequentialWorkerHostCallbacks,
    request: _AgentRunSequentialWorkerOperationRequest,
    dispatched: (
        _AgentRunSequentialWorkerOperationResult | _AgentRunSequentialWorkerDeferredResult
    ),
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    state: _AgentRunSequentialWorkerOperationState,
    send_operation_result: Callable[..., None],
) -> _AgentRunSequentialWorkerOperationResult:
    """Linearize final callback currentness with its exact IPC enqueue."""

    callback = getattr(host_callbacks, "callback_delivery_window", None)
    if not callable(callback):
        raise ValueError("sequential agent worker callback delivery is unavailable.")
    window = callback(
        operation=request.operation,
        operation_ordinal=request.operation_ordinal,
    )
    enter = getattr(window, "__enter__", None)
    exit_window = getattr(window, "__exit__", None)
    if not callable(enter) or not callable(exit_window):
        raise ValueError("sequential agent worker callback delivery is unavailable.")
    with window as delivery_current:
        if type(delivery_current) is not bool or not delivery_current:
            raise ValueError("sequential agent worker callback delivery was revoked.")
        result = dispatched
        if (
            request.operation == "computer_execution"
            and type(result) is _AgentRunSequentialWorkerOperationResult
            and result.state != "failed"
        ):
            raise ValueError("sequential agent worker computer callback bypassed custody.")
        if type(result) is not _AgentRunSequentialWorkerOperationResult:
            if request.operation not in {
                "computer_execution",
                *_TOOL_MODEL_OPERATIONS,
            }:
                raise ValueError("sequential agent worker callback result is invalid.")
            result = _materialize_deferred_result(dispatched, request=request)
            if result.state == "succeeded":
                result = _validate_and_record_operation_result(
                    request,
                    result,
                    semantic_input=semantic_input,
                    state=state,
                )
        send_operation_result(
            control,
            identity,
            affinity,
            result,
            deadline_monotonic_ns=(time.monotonic_ns() + _SEMANTIC_ENQUEUE_MAX_WAIT_NS),
        )
        return result


def _admit_operation_request(
    request: _AgentRunSequentialWorkerOperationRequest,
    *,
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    state: _AgentRunSequentialWorkerOperationState,
) -> None:
    payload = to_json_compatible(request.payload)
    if type(payload) is not dict:
        raise ValueError("sequential agent worker operation payload is invalid.")
    profile = semantic_input.provider_context["execution_profile"]
    if profile == UNIFIED_FUNCTION_TOOLS_PROFILE:
        if state.function_tools is None:
            state.function_tools = FunctionToolProtocolState(
                semantic_input.provider_context["tool_definitions"],
                maximum_model_rounds=semantic_input.provider_context["maximum_model_rounds"],
                unified=profile == UNIFIED_FUNCTION_TOOLS_PROFILE,
            )
        if request.operation in OPERATION_CALLBACKS:
            state.function_tools.admit_operation_callback(request.operation, payload)
        elif (
            request.operation == "memory_recall"
            and state.function_tools.pending_operation is not None
        ):
            raise ValueError("unified operation proposal is pending.")
    if request.operation in ("skill_catalog", "skill_read"):
        from branespace.kernel.domain.agents.skills.skill_resources import (
            SKILL_EXECUTION_PROFILES,
            validate_skill_request,
        )

        if semantic_input.provider_context["execution_profile"] not in SKILL_EXECUTION_PROFILES:
            raise ValueError("Skills require a current conversation Run.")
        validate_skill_request(request.operation, payload)
        return
    function_tools = (
        semantic_input.provider_context["execution_profile"]
        in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    )
    if (
        function_tools
        and state.function_tools is not None
        and request.operation
        in (
            "computer_execution",
            "computer_artifact_acquisition",
            "image_generation",
            "web_search",
            "memory_recall",
        )
    ):
        state.function_tools.require_retained_role()
    if request.operation == "computer_artifact_acquisition":
        if (
            semantic_input.provider_context["execution_profile"]
            not in (
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
                INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
                UNIFIED_FUNCTION_TOOLS_PROFILE,
            )
            or semantic_input.provider_context.get("computer_artifact_acquisition_available")
            is not True
            or set(payload) != {"request"}
        ):
            raise ValueError("computer artifact acquisition is unavailable.")
        AgentComputerArtifactRequest(payload["request"]).require_profile(profile)
        return
    if request.operation in _FUNCTION_TOOL_OPERATIONS:
        if not function_tools:
            raise ValueError("function tools require the exact v2 worker profile.")
        if request.operation in _TOOL_MODEL_OPERATIONS and (
            (request.operation == "tool_model_instruction_inference")
            != (
                profile
                in (INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE, UNIFIED_FUNCTION_TOOLS_PROFILE)
            )
        ):
            raise ValueError("function tool model profile is invalid.")
        if state.function_tools is None:
            state.function_tools = FunctionToolProtocolState(
                semantic_input.provider_context["tool_definitions"],
                maximum_model_rounds=semantic_input.provider_context["maximum_model_rounds"],
                unified=profile == UNIFIED_FUNCTION_TOOLS_PROFILE,
            )
        state.function_tools.admit(request.operation, payload)
        if request.operation != "tool_use":
            _require_layout(payload["layout"], state=state)
            _require_generation(payload["generation"])
            if request.operation == "tool_model_instruction_inference":
                _require_layout(payload["instructions"], state=state)
                if any(item["kind"] != "transient" for item in payload["instructions"]) or any(
                    item in payload["layout"] for item in payload["instructions"]
                ):
                    raise ValueError("model instruction handles are invalid.")
        return
    if request.operation == "seal_base":
        if set(payload) != {"blocks", "handle_ordinals"} or state.base_count is not None:
            raise ValueError("sequential agent worker base sealing is invalid.")
        blocks = _text_blocks(payload["blocks"])
        if blocks != to_json_compatible(semantic_input.request["goal"]):
            raise ValueError("sequential agent worker base sealing drifted.")
        _require_ordinals(payload["handle_ordinals"], count=len(blocks), start=0)
        state.base_count = len(blocks)
        return
    if request.operation == "emit_activity":
        _require_activity(payload)
        return
    if request.operation == "seal_transient":
        if set(payload) == {"settled_result", "handle_ordinals"}:
            selection = payload["settled_result"]
            if (
                not isinstance(selection, Mapping)
                or set(selection) != {"role", "operation_ordinal"}
                or selection["role"] not in {"computer_execution", "image_generation", "web_search"}
                or type(selection["operation_ordinal"]) is not int
                or selection["operation_ordinal"] < 1
            ):
                raise ValueError("Invalid settled callback selection.")
            blocks = (None,)
        elif set(payload) == {"blocks", "handle_ordinals"}:
            blocks = _text_blocks(payload["blocks"])
        else:
            raise ValueError("sequential agent worker transient sealing is invalid.")
        _require_ordinals(
            payload["handle_ordinals"],
            count=len(blocks),
            start=state.transient_count,
        )
        state.transient_count += len(blocks)
        return
    if request.operation == "memory_recall":
        if (
            payload
            or semantic_input.provider_context["memory_mode"] != "bound"
            or state.memory_recalled
        ):
            raise ValueError("sequential agent worker Memory recall is invalid.")
        state.memory_recalled = True
        return
    if request.operation == "model_inference":
        if function_tools or set(payload) != {"generation", "layout"}:
            raise ValueError("sequential agent worker model callback is invalid.")
        _require_generation(payload["generation"])
        _require_layout(payload["layout"], state=state)
        return
    if request.operation == "image_generation":
        if (
            semantic_input.provider_context["execution_profile"]
            not in (_NATIVE_TOOL_EXECUTION_PROFILES | AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES)
            or semantic_input.provider_context["image_generation_available"] is not True
            or set(payload) != {"display_name", "prompt"}
        ):
            raise ValueError("sequential agent worker image generation is invalid.")
        _require_native_tool_text(
            payload["prompt"],
            maximum_characters=IMAGE_GENERATE_MAX_PROMPT_CHARACTERS,
            maximum_bytes=IMAGE_GENERATE_MAX_PROMPT_UTF8_BYTES,
        )
        _require_safe_basename(payload["display_name"])
        return
    if request.operation == "web_search":
        if (
            semantic_input.provider_context["execution_profile"]
            not in (_NATIVE_TOOL_EXECUTION_PROFILES | AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES)
            or semantic_input.provider_context["web_search_available"] is not True
            or set(payload) != {"query"}
        ):
            raise ValueError("sequential agent worker web search is invalid.")
        _require_native_tool_text(
            payload["query"],
            maximum_characters=WEB_SEARCH_MAX_QUERY_CHARACTERS,
            maximum_bytes=WEB_SEARCH_MAX_QUERY_UTF8_BYTES,
        )
        return
    if request.operation == "computer_execution":
        if set(payload) != {"request"} or type(payload["request"]) is not dict:
            raise ValueError("sequential agent worker computer callback is invalid.")
        return
    raise ValueError("sequential agent worker operation is invalid.")


def _validate_and_record_operation_result(
    request: _AgentRunSequentialWorkerOperationRequest,
    result: _AgentRunSequentialWorkerOperationResult,
    *,
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    state: _AgentRunSequentialWorkerOperationState,
) -> _AgentRunSequentialWorkerOperationResult:
    payload = to_json_compatible(result.result)
    if request.operation in _FUNCTION_TOOL_OPERATIONS:
        if state.function_tools is None:
            raise ValueError("function tool protocol custody is missing.")
        if (
            semantic_input.provider_context["execution_profile"] == UNIFIED_FUNCTION_TOOLS_PROFILE
            and request.operation == "tool_model_instruction_inference"
            and payload.get("response_kind") == "operation_proposal"
        ):
            state.function_tools.observe_operation_model(payload)
            return result
        state.function_tools.observe(request.operation, payload)
        return result
    try:
        if request.operation in ("skill_catalog", "skill_read"):
            from branespace.kernel.domain.agents.skills.skill_resources import validate_skill_result

            validate_skill_result(request.operation, payload)
        elif request.operation in ("seal_base", "seal_transient"):
            if payload:
                raise ValueError("sequential agent worker seal response is invalid.")
        elif request.operation == "emit_activity":
            if payload:
                raise ValueError("sequential agent worker activity response is invalid.")
        elif request.operation == "memory_recall":
            state.memory_count = _memory_result_count(payload)
        elif request.operation == "model_inference":
            _require_model_result(payload)
        elif request.operation == "image_generation":
            _require_image_generation_result(payload)
        elif request.operation == "web_search":
            _require_web_search_result(payload)
        elif request.operation == "computer_artifact_acquisition":
            ComputerArtifactAcquisitionResult.for_request(
                AgentComputerArtifactRequest(request.payload["request"]), payload
            )
        elif request.operation == "computer_execution":
            _require_computer_result(
                payload,
                semantic_input=semantic_input,
                expected_allowance_ordinal=state.computer_count + 1,
            )
            state.computer_count += 1
        else:
            raise ValueError("sequential agent worker operation response is invalid.")
    except TypeError, ValueError:
        return _failed_operation_result(request, reason="response_invalid")
    if (
        semantic_input.provider_context["execution_profile"] == UNIFIED_FUNCTION_TOOLS_PROFILE
        and request.operation in OPERATION_CALLBACKS
        and state.function_tools is not None
        and state.function_tools.pending_operation is not None
    ):
        state.function_tools.settle_operation_callback()
    return result


def _materialize_deferred_result(
    custody: _AgentRunSequentialWorkerDeferredResult,
    *,
    request: _AgentRunSequentialWorkerOperationRequest,
) -> _AgentRunSequentialWorkerOperationResult:
    materialize = getattr(custody, "materialize_for_callback_delivery", None)
    if not callable(materialize):
        raise TypeError("deferred callback custody is invalid.")
    compatible = to_json_compatible(materialize())
    if type(compatible) is not dict:
        raise TypeError("deferred callback materialization is invalid.")
    error_schema = (
        "agent.run.sequential.callback_error.v2"
        if request.operation in _TOOL_MODEL_OPERATIONS
        else "agent.run.sequential.callback_error.v1"
    )
    state = "failed" if compatible.get("schema_id") == error_schema else "succeeded"
    return _AgentRunSequentialWorkerOperationResult(
        operation=request.operation,
        operation_ordinal=request.operation_ordinal,
        state=state,
        result=compatible,
    )


def _text_blocks(
    value: Any,
    *,
    allow_empty_text: bool = False,
) -> list[dict[str, Any]]:
    if type(value) is not list or not value:
        raise ValueError("sequential agent worker text blocks are invalid.")
    for block in value:
        if (
            type(block) is not dict
            or set(block) != {"text", "type"}
            or block["type"] != "text"
            or type(block["text"]) is not str
            or (not allow_empty_text and not block["text"])
            or any(0xD800 <= ord(character) <= 0xDFFF for character in block["text"])
        ):
            raise ValueError("sequential agent worker text blocks are invalid.")
    return value


def _require_ordinals(value: Any, *, count: int, start: int) -> None:
    if type(value) is not list or value != list(range(start, start + count)):
        raise ValueError("sequential agent worker handle ordinals are invalid.")


def _require_generation(value: Any) -> None:
    if type(value) is not dict or set(value) not in (set(), {"max_output_tokens"}):
        raise ValueError("sequential agent worker model generation is invalid.")
    if value:
        maximum = value["max_output_tokens"]
        if type(maximum) is not int or not 1 <= maximum <= (1 << 63) - 1:
            raise ValueError("sequential agent worker model generation is invalid.")


def _require_activity(value: Any) -> None:
    if type(value) is not dict or set(value) != {"kind", "payload"}:
        raise ValueError("sequential agent worker activity is invalid.")
    kind = value["kind"]
    payload = value["payload"]
    if type(payload) is not dict:
        raise ValueError("sequential agent worker activity is invalid.")
    fields = {
        "status": {"message"},
        "reasoning_summary": {"summary"},
        "tool_started": {"tool_name", "summary"},
        "tool_progress": {"tool_name", "summary"},
        "tool_completed": {"tool_name", "summary"},
        "tool_failed": {"tool_name", "summary"},
    }.get(kind)
    if fields is None or set(payload) != fields:
        raise ValueError("sequential agent worker activity is invalid.")
    for field in fields:
        text = payload[field]
        if type(text) is not str or not text.strip():
            raise ValueError("sequential agent worker activity is invalid.")


def _require_layout(
    value: Any,
    *,
    state: _AgentRunSequentialWorkerOperationState,
) -> None:
    if type(value) is not list or not value:
        raise ValueError("sequential agent worker model layout is invalid.")
    seen: set[tuple[str, int]] = set()
    for entry in value:
        if type(entry) is not dict or set(entry) != {"kind", "handle_ordinal"}:
            raise ValueError("sequential agent worker model layout is invalid.")
        kind = entry["kind"]
        ordinal = entry["handle_ordinal"]
        limits = {
            "base": state.base_count,
            "memory": state.memory_count,
            "transient": state.transient_count,
            "history": state.history_count,
        }
        limit = limits.get(kind)
        identity = (kind, ordinal)
        if (
            limit is None
            or type(ordinal) is not int
            or not 0 <= ordinal < limit
            or identity in seen
        ):
            raise ValueError("sequential agent worker model layout is invalid.")
        seen.add(identity)


def _memory_result_count(value: Any) -> int:
    if (
        type(value) is not dict
        or set(value) != {"items", "schema_id", "schema_version", "state"}
        or value["schema_id"] != "agent.run.sequential.memory_recall_size_shadow.v1"
        or value["schema_version"] != 1
        or value["state"] not in ("empty", "contributed")
        or type(value["items"]) is not list
    ):
        raise ValueError("sequential agent worker Memory result is invalid.")
    items = value["items"]
    if len(items) > 32 or (value["state"] == "empty") != (not items):
        raise ValueError("sequential agent worker Memory result is invalid.")
    aggregate_bytes = 0
    for ordinal, item in enumerate(items):
        text = item.get("text") if type(item) is dict else None
        if type(text) is str:
            aggregate_bytes += len(text.encode("utf-8"))
        if (
            type(item) is not dict
            or set(item) != {"handle_ordinal", "item_ordinal", "text"}
            or item["handle_ordinal"] != ordinal
            or item["item_ordinal"] != ordinal
            or type(text) is not str
            or not text
            or len(text) > 8_192
            or aggregate_bytes > 1_048_576
            or any(0xD800 <= ord(character) <= 0xDFFF for character in text)
        ):
            raise ValueError("sequential agent worker Memory result is invalid.")
    return len(items)


def _require_model_result(value: Any) -> None:
    if (
        type(value) is not dict
        or set(value) != {"output", "schema_id", "schema_version", "stop_reason"}
        or value["schema_id"] != "agent.run.sequential.model_callback_result.v1"
        or value["schema_version"] != 1
        or value["stop_reason"] not in (None, "complete", "max_output_tokens", "provider_stopped")
    ):
        raise ValueError("sequential agent worker model result is invalid.")
    _text_blocks(value["output"], allow_empty_text=True)


def _require_image_generation_result(value: Any) -> None:
    if (
        type(value) is not dict
        or set(value) != {"artifact", "schema_id", "schema_version"}
        or value["schema_id"] != "agent.run.sequential.image_generation_result.v1"
        or value["schema_version"] != 1
        or type(value["artifact"]) is not dict
    ):
        raise ValueError("sequential agent worker image generation result is invalid.")
    artifact = value["artifact"]
    if (
        set(artifact) != {"display_name", "media_type", "sha256", "size_bytes"}
        or artifact["media_type"] not in IMAGE_GENERATE_MEDIA_TYPES
        or type(artifact["size_bytes"]) is not int
        or not 1 <= artifact["size_bytes"] <= IMAGE_GENERATE_MAX_CONTENT_BYTES
        or type(artifact["sha256"]) is not str
        or len(artifact["sha256"]) != 71
        or not artifact["sha256"].startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in artifact["sha256"][7:])
    ):
        raise ValueError("sequential agent worker image generation result is invalid.")
    _require_safe_basename(artifact["display_name"])


def _require_web_search_result(value: Any) -> None:
    if (
        type(value) is not dict
        or set(value) != {"answer", "schema_id", "schema_version", "sources"}
        or value["schema_id"] != "agent.run.sequential.web_search_result.v1"
        or value["schema_version"] != 1
    ):
        raise ValueError("sequential agent worker web search result is invalid.")
    _require_native_tool_text(
        value["answer"],
        maximum_characters=WEB_SEARCH_MAX_ANSWER_CHARACTERS,
        maximum_bytes=WEB_SEARCH_MAX_ANSWER_UTF8_BYTES,
    )
    sources = value["sources"]
    if type(sources) is not list or not 1 <= len(sources) <= 8:
        raise ValueError("sequential agent worker web search sources are invalid.")
    seen: set[str] = set()
    for ordinal, source in enumerate(sources, start=1):
        if (
            type(source) is not dict
            or set(source) != {"source_ordinal", "title", "url"}
            or source["source_ordinal"] != ordinal
        ):
            raise ValueError("sequential agent worker web search source is invalid.")
        title = _require_native_tool_text(
            source["title"],
            maximum_characters=WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS,
            maximum_bytes=WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES,
        )
        if title != title.strip():
            raise ValueError("sequential agent worker web search source is invalid.")
        url = _require_native_tool_text(
            source["url"],
            maximum_characters=WEB_SEARCH_MAX_SOURCE_URL_BYTES,
            maximum_bytes=WEB_SEARCH_MAX_SOURCE_URL_BYTES,
        )
        if url in seen or url != normalize_web_search_source_url(url):
            raise ValueError("sequential agent worker web search source is invalid.")
        seen.add(url)


def _require_native_tool_text(
    value: Any,
    *,
    maximum_characters: int,
    maximum_bytes: int,
) -> str:
    if (
        type(value) is not str
        or not value
        or len(value) > maximum_characters
        or len(value.encode("utf-8")) > maximum_bytes
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise ValueError("sequential agent worker native tool text is invalid.")
    return value


def _require_safe_basename(value: Any) -> str:
    name = _require_native_tool_text(
        value,
        maximum_characters=IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES,
        maximum_bytes=IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES,
    )
    if (
        unicodedata.normalize("NFC", name) != name
        or name in {".", ".."}
        or "/" in name
        or "\\" in name
        or any(not character.isprintable() for character in name)
        or name != name.strip()
        or not name.casefold().endswith((".png", ".jpg", ".jpeg", ".webp"))
    ):
        raise ValueError("sequential agent worker image display name is invalid.")
    return name


def _require_computer_result(
    value: Any,
    *,
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    expected_allowance_ordinal: int,
) -> None:
    if (
        type(value) is not dict
        or set(value)
        != {
            "allowance_ordinal",
            "allowance_remaining",
            "delegation_state",
            "response",
            "schema_id",
            "schema_version",
        }
        or value["schema_id"] != "agent.run.sequential.computer_callback_result.v1"
        or value["schema_version"] != 1
    ):
        raise ValueError("sequential agent worker computer result is invalid.")
    ordinal = value["allowance_ordinal"]
    remaining = value["allowance_remaining"]
    delegation_state = value["delegation_state"]
    plan = semantic_input.provider_context["computer_plan"]
    allowance_total = plan["allowance_total"]
    if (
        type(ordinal) is not int
        or ordinal != expected_allowance_ordinal
        or type(remaining) is not int
        or remaining != allowance_total - ordinal
        or remaining < 0
        or delegation_state not in ("active", "exhausted", "expired")
        or (delegation_state == "exhausted") != (remaining == 0)
    ):
        raise ValueError("sequential agent worker computer allowance is invalid.")
    descriptor = plan["safe_resource_descriptor"]
    validate_computer_execution_response_payload(
        value["response"],
        contract_id=descriptor["contract_id"],
    )


def _failed_operation_result(
    request: _AgentRunSequentialWorkerOperationRequest,
    *,
    reason: str,
) -> _AgentRunSequentialWorkerOperationResult:
    if request.operation == "computer_artifact_acquisition":
        return _AgentRunSequentialWorkerOperationResult(
            operation=request.operation,
            operation_ordinal=request.operation_ordinal,
            state="failed",
            result={
                "schema_id": COMPUTER_ARTIFACT_CALLBACK_ERROR_SCHEMA_ID,
                "schema_version": 1,
                "role": "computer_artifact_acquisition",
                "reason": reason,
            },
        )
    role = {
        "tool_use": "tool_use",
        "tool_model_inference": "tool_model_inference",
        "tool_model_composed_inference": "tool_model_composed_inference",
        "tool_model_instruction_inference": "tool_model_instruction_inference",
        "computer_execution": "computer_execution",
        "image_generation": "image_generation",
        "memory_recall": "memory_recall",
        "model_inference": "model_inference",
        "seal_base": "model_inference",
        "seal_transient": "model_inference",
        "skill_catalog": "model_inference",
        "skill_read": "model_inference",
        "web_search": "web_search",
    }[request.operation]
    return _AgentRunSequentialWorkerOperationResult(
        operation=request.operation,
        operation_ordinal=request.operation_ordinal,
        state="failed",
        result={
            "schema_id": "agent.run.sequential.callback_error.v2"
            if request.operation in _FUNCTION_TOOL_OPERATIONS
            else "agent.run.sequential.callback_error.v1",
            "schema_version": 2 if request.operation in _FUNCTION_TOOL_OPERATIONS else 1,
            "role": role,
            "reason": reason,
        },
    )
