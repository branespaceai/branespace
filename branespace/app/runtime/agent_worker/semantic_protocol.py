"""Closed semantic frames for one trusted sequential agent worker session."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from threading import Lock, get_ident
from typing import Any, NoReturn

from branespace.app.runtime.agent_worker.protocol import (
    _MAX_SEMANTIC_FRAME_BYTES,
    _PROTOCOL,
    _AgentRunSequentialWorkerIdentity,
    _close_body,
    _receive_any_frame,
    _receive_frame,
    _require_canonical_uuid,
    _require_close_body,
    _require_exact_fields,
    _send_frame,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunProviderResult,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    validate_agent_run_sequential_computer_plan_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    parse_computer_resource_descriptor,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    HISTORICAL_MAXIMUM_MODEL_ROUNDS,
    AgentRunPolicy,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import (
    tool_definition_set_digest,
    validate_tool_definitions,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition import (
    ComputerArtifactAcquisitionCallbackError,
)

_START_KIND = "semantic_start"
_OPERATION_REQUEST_KIND = "operation_request"
_OPERATION_RESULT_KIND = "operation_result"
_FINAL_RESULT_KIND = "final_result"
_WORKER_FAILURE_KIND = "worker_failure"
_WORKER_FAILURE_REASONS = frozenset(
    ("agent_result_invalid", "worker_failed", "worker_protocol_invalid")
)

_PROVIDER_CONTEXT_SCHEMA_ID = "agent.run.sequential.provider_context.v1"
_WORKER_SETTINGS_SCHEMA_ID = "agent.run.sequential.worker_settings.v1"
_COMPUTER_PLAN_SCHEMA_ID = "agent.run.sequential.computer_plan.v1"
_COMPUTER_OUTPUT_FLOW_ID = "computer.output_to_agent_bound_model_and_local_operator.v1"

_MAX_AGENT_REQUEST_CANONICAL_BYTES = 1_048_576
_MAX_AGENT_PROVIDER_RESULT_CANONICAL_BYTES = 1_048_576
_MAX_WORKER_SETTINGS_CANONICAL_BYTES = 1_048_576
_MAX_MEMORY_RESULT_CANONICAL_BYTES = 2_097_152
_MAX_MODEL_RESULT_CANONICAL_BYTES = 2_097_152
_MAX_COMPUTER_RESULT_CANONICAL_BYTES = 3_145_728
_MAX_ACTIVITY_RESULT_CANONICAL_BYTES = 16 * 1024
_MAX_NATIVE_TOOL_RESULT_CANONICAL_BYTES = 524_288
_SEMANTIC_ENQUEUE_MAX_WAIT_NS = 2_000_000_000
_SEMANTIC_START_PLACEHOLDER_UUID = "00000000-0000-4000-8000-000000000000"
_SEMANTIC_START_PREFLIGHT_GUARD = object()

_START_FIELDS = frozenset(
    (
        "launch_nonce",
        "provider_context",
        "request",
        "run_id",
        "session_id",
        "worker_generation_id",
    )
)
_OPERATION_REQUEST_FIELDS = frozenset(
    (
        "launch_nonce",
        "operation",
        "operation_ordinal",
        "payload",
        "run_id",
        "session_id",
        "worker_generation_id",
    )
)
_OPERATION_RESULT_FIELDS = frozenset(
    (
        "launch_nonce",
        "operation",
        "operation_ordinal",
        "result",
        "run_id",
        "session_id",
        "state",
        "worker_generation_id",
    )
)
_FINAL_RESULT_FIELDS = frozenset(
    (
        "launch_nonce",
        "provider_result",
        "run_id",
        "session_id",
        "worker_generation_id",
    )
)
_WORKER_FAILURE_FIELDS = frozenset(
    ("launch_nonce", "reason", "run_id", "session_id", "worker_generation_id")
)
_PROVIDER_CONTEXT_V1_FIELDS = frozenset(
    (
        "binding_digest",
        "computer_plan",
        "execution_profile",
        "memory_mode",
        "plugin_settings",
        "schema_id",
        "schema_version",
    )
)
_PROVIDER_CONTEXT_V2_FIELDS = _PROVIDER_CONTEXT_V1_FIELDS | frozenset(
    ("image_generation_available", "web_search_available")
)
_FUNCTION_TOOL_CONTEXT_FIELDS = _PROVIDER_CONTEXT_V2_FIELDS | frozenset(
    {
        "tool_definitions",
        "tool_binding_set_digest",
        "tool_definition_set_digest",
        "maximum_model_rounds",
        "computer_artifact_acquisition_available",
    }
)
_WORKER_SETTINGS_FIELDS = frozenset(
    (
        "manifest_digest",
        "plugin_id",
        "plugin_version",
        "revision",
        "schema_id",
        "schema_version",
        "settings",
    )
)
_COMPUTER_PLAN_FIELDS = frozenset(
    (
        "agent_worker_containment",
        "allowance_total",
        "approved_cwd",
        "approved_predicates",
        "computer_output_flow_id",
        "delegation_expires_at",
        "mediated_callbacks_only",
        "principal_class",
        "role_alias",
        "safe_resource_descriptor",
        "schema_id",
        "schema_version",
    )
)
_TOOL_MODEL_OPERATIONS = (
    "tool_model_inference",
    "tool_model_composed_inference",
    "tool_model_instruction_inference",
)
_FUNCTION_TOOL_OPERATIONS = ("tool_use", *_TOOL_MODEL_OPERATIONS)
_OPERATIONS = frozenset(
    (
        "computer_execution",
        "computer_artifact_acquisition",
        "emit_activity",
        "image_generation",
        "memory_recall",
        "model_inference",
        "seal_base",
        "seal_transient",
        "web_search",
        *_FUNCTION_TOOL_OPERATIONS,
        "skill_catalog",
        "skill_read",
    )
)
_CALLBACK_ERROR_REASONS = frozenset(
    (
        "authority_denied",
        "binding_changed",
        "cancelled",
        "outcome_unknown",
        "protocol_invalid",
        "provider_failed",
        "response_invalid",
        "unavailable",
    )
)


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialWorkerSemanticInput:
    """Exact immutable values admitted only after the identity handshake."""

    request: Mapping[str, Any] = field(repr=False)
    provider_context: Mapping[str, Any] = field(repr=False)
    run_id: str
    session_id: str

    def __post_init__(self) -> None:
        request = AgentRunRequest.from_sequential_payload(self.request)
        context = _validate_provider_context(self.provider_context)
        _require_canonical_size(
            request.payload,
            maximum=_MAX_AGENT_REQUEST_CANONICAL_BYTES,
            label="request",
        )
        run_id = _require_canonical_uuid(self.run_id)
        session_id = _require_canonical_uuid(self.session_id)
        object.__setattr__(self, "request", request.payload)
        object.__setattr__(self, "provider_context", context)
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "session_id", session_id)

    @property
    def affinity(self) -> _AgentRunSequentialWorkerSemanticAffinity:
        return _AgentRunSequentialWorkerSemanticAffinity(
            run_id=self.run_id,
            session_id=self.session_id,
        )

    def __repr__(self) -> str:
        return "<sequential agent worker semantic input>"


class _AgentRunSequentialWorkerSemanticStartPreflight:
    """One-use process-local proof that the complete start frame was admitted."""

    __slots__ = (
        "_claimed",
        "_frame_bytes",
        "_lock",
        "_owner_thread_id",
        "_semantic_input",
    )

    def __init__(
        self,
        *,
        semantic_input: AgentRunSequentialWorkerSemanticInput,
        frame_bytes: int,
        _guard: object,
    ) -> None:
        if (
            _guard is not _SEMANTIC_START_PREFLIGHT_GUARD
            or type(semantic_input) is not AgentRunSequentialWorkerSemanticInput
            or type(frame_bytes) is not int
            or not 0 < frame_bytes <= _MAX_SEMANTIC_FRAME_BYTES
        ):
            raise TypeError("sequential agent worker semantic start preflight is invalid.")
        self._semantic_input = semantic_input
        self._frame_bytes = frame_bytes
        self._owner_thread_id = get_ident()
        self._lock = Lock()
        self._claimed = False

    def _claim_for_launched_worker(
        self,
        *,
        launch_nonce: str,
        worker_generation_id: str,
    ) -> AgentRunSequentialWorkerSemanticInput:
        """Correlate the admitted frame with the exact post-handshake UUIDs."""

        with self._lock:
            if get_ident() != self._owner_thread_id or self._claimed:
                raise RuntimeError(
                    "sequential agent worker semantic start preflight is unavailable."
                )
            self._claimed = True
            semantic_input = self._semantic_input
            actual_bytes = _semantic_start_frame_size(
                semantic_input,
                launch_nonce=_require_canonical_uuid(launch_nonce),
                worker_generation_id=_require_canonical_uuid(worker_generation_id),
            )
            if actual_bytes != self._frame_bytes:
                raise RuntimeError("sequential agent worker semantic start preflight drifted.")
            return semantic_input

    def __copy__(self) -> NoReturn:
        raise TypeError("sequential agent worker semantic start preflight is process-local.")

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError("sequential agent worker semantic start preflight is process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential agent worker semantic start preflight is process-local.")

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError("sequential agent worker semantic start preflight is process-local.")

    def __repr__(self) -> str:
        return "<sequential agent worker semantic start preflight>"


def _preflight_agent_run_sequential_worker_semantic_start(
    semantic_input: AgentRunSequentialWorkerSemanticInput,
) -> _AgentRunSequentialWorkerSemanticStartPreflight:
    """Admit the complete immutable start frame before a child is launched."""

    if type(semantic_input) is not AgentRunSequentialWorkerSemanticInput:
        raise TypeError("sequential agent worker semantic input is invalid.")
    frame_bytes = _semantic_start_frame_size(
        semantic_input,
        launch_nonce=_SEMANTIC_START_PLACEHOLDER_UUID,
        worker_generation_id=_SEMANTIC_START_PLACEHOLDER_UUID,
    )
    return _AgentRunSequentialWorkerSemanticStartPreflight(
        semantic_input=semantic_input,
        frame_bytes=frame_bytes,
        _guard=_SEMANTIC_START_PREFLIGHT_GUARD,
    )


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunSequentialWorkerSemanticAffinity:
    run_id: str
    session_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "run_id", _require_canonical_uuid(self.run_id))
        object.__setattr__(self, "session_id", _require_canonical_uuid(self.session_id))


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunSequentialWorkerOperationRequest:
    operation: str
    operation_ordinal: int
    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        if self.operation not in _OPERATIONS:
            raise ValueError("sequential agent worker operation is invalid.")
        _require_positive_integer("operation_ordinal", self.operation_ordinal)
        payload = _freeze_object(self.payload)
        if self.operation == "emit_activity":
            _require_canonical_size(
                payload,
                maximum=_MAX_ACTIVITY_RESULT_CANONICAL_BYTES,
                label="activity",
            )
        object.__setattr__(self, "payload", payload)


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunSequentialWorkerOperationResult:
    operation: str
    operation_ordinal: int
    state: str
    result: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        if self.operation not in _OPERATIONS:
            raise ValueError("sequential agent worker operation is invalid.")
        _require_positive_integer("operation_ordinal", self.operation_ordinal)
        if self.state not in ("succeeded", "failed"):
            raise ValueError("sequential agent worker operation state is invalid.")
        result = _freeze_object(self.result)
        if self.operation == "emit_activity" and self.state != "succeeded":
            raise ValueError("sequential agent worker activity result is invalid.")
        if self.state == "failed":
            _validate_callback_error(result, operation=self.operation)
        else:
            maximum = {
                "computer_execution": _MAX_COMPUTER_RESULT_CANONICAL_BYTES,
                "computer_artifact_acquisition": 4096,
                "emit_activity": _MAX_ACTIVITY_RESULT_CANONICAL_BYTES,
                "image_generation": _MAX_NATIVE_TOOL_RESULT_CANONICAL_BYTES,
                "memory_recall": _MAX_MEMORY_RESULT_CANONICAL_BYTES,
                "model_inference": _MAX_MODEL_RESULT_CANONICAL_BYTES,
                "seal_base": _MAX_MODEL_RESULT_CANONICAL_BYTES,
                "seal_transient": _MAX_MODEL_RESULT_CANONICAL_BYTES,
                "web_search": _MAX_NATIVE_TOOL_RESULT_CANONICAL_BYTES,
                "tool_model_inference": 524_288,
                "tool_model_composed_inference": 524_288,
                "tool_model_instruction_inference": 2 * 524_288 + 4096,
                "tool_use": 8192,
                "skill_catalog": 524288,
                "skill_read": 524288,
            }[self.operation]
            _require_canonical_size(result, maximum=maximum, label="operation result")
        object.__setattr__(self, "result", result)


def _send_semantic_start(
    stream: Any,
    identity: _AgentRunSequentialWorkerIdentity,
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    *,
    deadline_monotonic_ns: int,
) -> None:
    if type(semantic_input) is not AgentRunSequentialWorkerSemanticInput:
        raise TypeError("sequential agent worker semantic input is invalid.")
    _require_semantic_profile(identity, semantic_input)
    _send_frame(
        stream,
        kind=_START_KIND,
        body=_semantic_start_body(
            semantic_input,
            launch_nonce=identity.launch_nonce,
            worker_generation_id=identity.worker_generation_id,
        ),
        deadline_monotonic_ns=deadline_monotonic_ns,
        max_frame_bytes=_MAX_SEMANTIC_FRAME_BYTES,
    )


def _require_semantic_profile(identity, semantic_input) -> None:
    supplied_execution_profile = semantic_input.provider_context["execution_profile"]
    if (
        identity.execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
        or supplied_execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    ) and supplied_execution_profile != identity.execution_profile:
        raise ValueError("function tool worker profile differs from its launch identity.")


def _receive_semantic_start(
    stream: Any,
    identity: _AgentRunSequentialWorkerIdentity,
    *,
    deadline_monotonic_ns: int,
) -> AgentRunSequentialWorkerSemanticInput:
    body = _receive_frame(
        stream,
        expected_kind=_START_KIND,
        deadline_monotonic_ns=deadline_monotonic_ns,
        max_frame_bytes=_MAX_SEMANTIC_FRAME_BYTES,
    )
    _require_exact_fields(body, _START_FIELDS)
    affinity = _AgentRunSequentialWorkerSemanticAffinity(
        run_id=body["run_id"],
        session_id=body["session_id"],
    )
    _require_identity_fields(body, identity, affinity)
    semantic_input = AgentRunSequentialWorkerSemanticInput(
        request=body["request"],
        provider_context=body["provider_context"],
        run_id=affinity.run_id,
        session_id=affinity.session_id,
    )
    _require_semantic_profile(identity, semantic_input)
    return semantic_input


def _send_operation_request(
    stream: Any,
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity,
    request: _AgentRunSequentialWorkerOperationRequest,
    *,
    deadline_monotonic_ns: int | None,
) -> None:
    if type(request) is not _AgentRunSequentialWorkerOperationRequest:
        raise TypeError("sequential agent worker operation request is invalid.")
    _send_semantic_frame(
        stream,
        kind=_OPERATION_REQUEST_KIND,
        identity=identity,
        affinity=affinity,
        values={
            "operation": request.operation,
            "operation_ordinal": request.operation_ordinal,
            "payload": to_json_compatible(request.payload),
        },
        deadline_monotonic_ns=deadline_monotonic_ns,
    )


def _receive_worker_message(
    stream: Any,
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity,
    *,
    deadline_monotonic_ns: int | None,
) -> tuple[str, Any]:
    kind, body = _receive_any_frame(
        stream,
        allowed_kinds=frozenset(
            (_OPERATION_REQUEST_KIND, _FINAL_RESULT_KIND, _WORKER_FAILURE_KIND)
        ),
        deadline_monotonic_ns=deadline_monotonic_ns,
        max_frame_bytes=_MAX_SEMANTIC_FRAME_BYTES,
    )
    if kind == _OPERATION_REQUEST_KIND:
        _require_exact_fields(body, _OPERATION_REQUEST_FIELDS)
        _require_identity_fields(body, identity, affinity)
        return kind, _AgentRunSequentialWorkerOperationRequest(
            operation=body["operation"],
            operation_ordinal=body["operation_ordinal"],
            payload=body["payload"],
        )
    if kind == _FINAL_RESULT_KIND:
        _require_exact_fields(body, _FINAL_RESULT_FIELDS)
        _require_identity_fields(body, identity, affinity)
        provider_result = AgentRunProviderResult.from_payload(body["provider_result"])
        _require_canonical_size(
            provider_result.payload,
            maximum=_MAX_AGENT_PROVIDER_RESULT_CANONICAL_BYTES,
            label="provider result",
        )
        return kind, provider_result
    _require_exact_fields(
        body,
        _WORKER_FAILURE_FIELDS | {"diagnostics"}
        if "diagnostics" in body
        else _WORKER_FAILURE_FIELDS,
    )
    _require_identity_fields(body, identity, affinity)
    if body["reason"] not in _WORKER_FAILURE_REASONS:
        raise ValueError("sequential agent worker failure is invalid.")
    from branespace.app.runtime.agent_worker.diagnostics import report_worker_failure

    report_worker_failure(
        identity=identity,
        affinity=affinity,
        reason=body["reason"],
        diagnostics=body.get("diagnostics"),
    )
    return kind, body["reason"]


def _send_operation_result(
    stream: Any,
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity,
    result: _AgentRunSequentialWorkerOperationResult,
    *,
    deadline_monotonic_ns: int | None,
) -> None:
    if type(result) is not _AgentRunSequentialWorkerOperationResult:
        raise TypeError("sequential agent worker operation result is invalid.")
    _send_semantic_frame(
        stream,
        kind=_OPERATION_RESULT_KIND,
        identity=identity,
        affinity=affinity,
        values={
            "operation": result.operation,
            "operation_ordinal": result.operation_ordinal,
            "result": to_json_compatible(result.result),
            "state": result.state,
        },
        deadline_monotonic_ns=deadline_monotonic_ns,
    )


def _receive_operation_result(
    stream: Any,
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity,
    *,
    operation: str,
    operation_ordinal: int,
    deadline_monotonic_ns: int | None,
) -> _AgentRunSequentialWorkerOperationResult:
    body = _receive_frame(
        stream,
        expected_kind=_OPERATION_RESULT_KIND,
        deadline_monotonic_ns=deadline_monotonic_ns,
        max_frame_bytes=_MAX_SEMANTIC_FRAME_BYTES,
    )
    _require_exact_fields(body, _OPERATION_RESULT_FIELDS)
    _require_identity_fields(body, identity, affinity)
    result = _AgentRunSequentialWorkerOperationResult(
        operation=body["operation"],
        operation_ordinal=body["operation_ordinal"],
        state=body["state"],
        result=body["result"],
    )
    if result.operation != operation or result.operation_ordinal != operation_ordinal:
        raise ValueError("sequential agent worker operation response drifted.")
    return result


def _send_final_result(
    stream: Any,
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity,
    result: AgentRunProviderResult,
    *,
    deadline_monotonic_ns: int | None,
) -> None:
    if type(result) is not AgentRunProviderResult:
        raise TypeError("sequential agent worker provider result is invalid.")
    _require_canonical_size(
        result.payload,
        maximum=_MAX_AGENT_PROVIDER_RESULT_CANONICAL_BYTES,
        label="provider result",
    )
    _send_semantic_frame(
        stream,
        kind=_FINAL_RESULT_KIND,
        identity=identity,
        affinity=affinity,
        values={"provider_result": to_json_compatible(result.payload)},
        deadline_monotonic_ns=deadline_monotonic_ns,
    )


def _send_worker_failure(
    stream: Any,
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity,
    *,
    reason: str,
    deadline_monotonic_ns: int | None,
    diagnostics=None,
) -> None:
    if reason not in _WORKER_FAILURE_REASONS:
        raise ValueError("sequential agent worker failure is invalid.")
    _send_semantic_frame(
        stream,
        kind=_WORKER_FAILURE_KIND,
        identity=identity,
        affinity=affinity,
        values={"reason": reason}
        | ({"diagnostics": diagnostics} if diagnostics is not None else {}),
        deadline_monotonic_ns=deadline_monotonic_ns,
    )


def _send_semantic_frame(
    stream: Any,
    *,
    kind: str,
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity,
    values: dict[str, Any],
    deadline_monotonic_ns: int | None,
) -> None:
    _send_frame(
        stream,
        kind=kind,
        body={**_semantic_identity_body(identity, affinity), **values},
        deadline_monotonic_ns=deadline_monotonic_ns,
        max_frame_bytes=_MAX_SEMANTIC_FRAME_BYTES,
    )


def _require_identity_fields(
    body: dict[str, Any],
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity,
) -> None:
    _require_close_body(
        {
            "launch_nonce": body.get("launch_nonce"),
            "worker_generation_id": body.get("worker_generation_id"),
        },
        identity,
    )
    if (
        type(affinity) is not _AgentRunSequentialWorkerSemanticAffinity
        or body.get("run_id") != affinity.run_id
        or body.get("session_id") != affinity.session_id
    ):
        raise ValueError("sequential agent worker semantic affinity drifted.")


def _semantic_identity_body(
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity,
) -> dict[str, Any]:
    if type(affinity) is not _AgentRunSequentialWorkerSemanticAffinity:
        raise TypeError("sequential agent worker semantic affinity is invalid.")
    return {
        **_close_body(identity),
        "run_id": affinity.run_id,
        "session_id": affinity.session_id,
    }


def _semantic_start_body(
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    *,
    launch_nonce: str,
    worker_generation_id: str,
) -> dict[str, Any]:
    if type(semantic_input) is not AgentRunSequentialWorkerSemanticInput:
        raise TypeError("sequential agent worker semantic input is invalid.")
    return {
        "launch_nonce": _require_canonical_uuid(launch_nonce),
        "provider_context": to_json_compatible(semantic_input.provider_context),
        "request": to_json_compatible(semantic_input.request),
        "run_id": semantic_input.run_id,
        "session_id": semantic_input.session_id,
        "worker_generation_id": _require_canonical_uuid(worker_generation_id),
    }


def _semantic_start_frame_size(
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    *,
    launch_nonce: str,
    worker_generation_id: str,
) -> int:
    payload = canonical_json_bytes(
        {
            "body": _semantic_start_body(
                semantic_input,
                launch_nonce=launch_nonce,
                worker_generation_id=worker_generation_id,
            ),
            "kind": _START_KIND,
            "protocol": _PROTOCOL,
        }
    )
    if not payload or len(payload) > _MAX_SEMANTIC_FRAME_BYTES:
        raise ValueError("sequential agent worker semantic start frame is out of bounds.")
    return len(payload)


def _validate_provider_context(value: Any) -> Mapping[str, Any]:
    if type(value) is not dict:
        raise ValueError("sequential agent worker provider context is invalid.")
    function_tools = value.get("execution_profile") in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    tool_profile = (
        value.get("execution_profile")
        in {
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        }
        or function_tools
    )
    fields = _PROVIDER_CONTEXT_V2_FIELDS if tool_profile else _PROVIDER_CONTEXT_V1_FIELDS
    if function_tools:
        fields = _FUNCTION_TOOL_CONTEXT_FIELDS
        if "maximum_model_rounds" not in value:
            # Retained private callers predate captured Agent policy metadata.
            value = {**value, "maximum_model_rounds": HISTORICAL_MAXIMUM_MODEL_ROUNDS}
        if "computer_artifact_acquisition_available" not in value:
            value = {**value, "computer_artifact_acquisition_available": False}
    context = _object(
        value,
        fields,
        "provider context",
    )
    if (
        context["schema_id"]
        != (
            "agent.run.sequential.provider_context.v2"
            if function_tools
            else _PROVIDER_CONTEXT_SCHEMA_ID
        )
        or type(context["schema_version"]) is not int
        or context["schema_version"] != (2 if function_tools else 1)
        or context["execution_profile"] not in AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES
        or context["memory_mode"] not in ("disabled", "bound")
    ):
        raise ValueError("sequential agent worker provider context is invalid.")
    if tool_profile and (
        type(context["image_generation_available"]) is not bool
        or type(context["web_search_available"]) is not bool
    ):
        raise ValueError("sequential agent worker native-tool availability is invalid.")
    _require_sha256("binding_digest", context["binding_digest"])
    if function_tools:
        available = context["computer_artifact_acquisition_available"]
        if type(available) is not bool or (
            available
            and context["execution_profile"]
            not in (
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
                INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
                UNIFIED_FUNCTION_TOOLS_PROFILE,
            )
        ):
            raise ValueError("computer artifact acquisition is unavailable.")
        AgentRunPolicy(maximum_model_rounds=context["maximum_model_rounds"])
        definitions = validate_tool_definitions(context["tool_definitions"])
        if (
            tool_definition_set_digest(context["tool_binding_set_digest"], definitions)
            != context["tool_definition_set_digest"]
        ):
            raise ValueError("function tool definition commitments are invalid.")
    _validate_worker_settings(context["plugin_settings"])
    try:
        computer_plan = to_json_compatible(
            validate_agent_run_sequential_computer_plan_payload(context["computer_plan"])
        )
    except TypeError, ValueError:
        raise ValueError("sequential agent worker computer plan is invalid.") from None
    _validate_computer_plan(computer_plan)
    context = {**context, "computer_plan": computer_plan}
    return _freeze_object(context)


def _validate_worker_settings(value: Any) -> None:
    settings = _object(value, _WORKER_SETTINGS_FIELDS, "worker settings")
    if settings["schema_id"] != _WORKER_SETTINGS_SCHEMA_ID or settings["schema_version"] != 1:
        raise ValueError("sequential agent worker settings are invalid.")
    for field_name in ("plugin_id", "plugin_version"):
        _require_text(field_name, settings[field_name])
    _require_sha256("manifest_digest", settings["manifest_digest"])
    revision = settings["revision"]
    if revision is not None:
        _require_text("revision", revision)
    document = _object(settings["settings"], None, "settings document")
    if revision is None and document:
        raise ValueError("sequential agent worker settings revision is invalid.")
    _require_canonical_size(
        settings,
        maximum=_MAX_WORKER_SETTINGS_CANONICAL_BYTES,
        label="worker settings",
    )


def _validate_computer_plan(value: Any) -> None:
    plan = _object(value, _COMPUTER_PLAN_FIELDS, "computer plan")
    if (
        plan["schema_id"] != _COMPUTER_PLAN_SCHEMA_ID
        or plan["schema_version"] != 1
        or plan["role_alias"] != "computer"
        or plan["principal_class"] != "current_user"
        or plan["computer_output_flow_id"] != _COMPUTER_OUTPUT_FLOW_ID
        or plan["mediated_callbacks_only"] is not True
        or plan["agent_worker_containment"] != "none"
    ):
        raise ValueError("sequential agent worker computer plan is invalid.")
    parse_computer_resource_descriptor(plan["safe_resource_descriptor"])
    _require_text("approved_cwd", plan["approved_cwd"])
    predicates = plan["approved_predicates"]
    if type(predicates) is not list or not 1 <= len(predicates) <= 16:
        raise ValueError("sequential agent worker computer predicates are invalid.")
    for predicate in predicates:
        _object(predicate, None, "computer predicate")
    allowance = _require_positive_integer("allowance_total", plan["allowance_total"])
    if allowance > MAX_EXACT_INTEGER:
        raise ValueError("sequential agent worker computer allowance is invalid.")
    _require_text("delegation_expires_at", plan["delegation_expires_at"])


def _validate_callback_error(value: Mapping[str, Any], *, operation: str) -> None:
    if operation == "computer_artifact_acquisition":
        ComputerArtifactAcquisitionCallbackError(value)
        return
    if set(value) != {"reason", "role", "schema_id", "schema_version"}:
        raise ValueError("sequential agent worker callback error is invalid.")
    expected_role = {
        "tool_model_inference": "tool_model_inference",
        "tool_model_composed_inference": "tool_model_composed_inference",
        "tool_model_instruction_inference": "tool_model_instruction_inference",
        "tool_use": "tool_use",
        "computer_execution": "computer_execution",
        "image_generation": "image_generation",
        "memory_recall": "memory_recall",
        "model_inference": "model_inference",
        "seal_base": "model_inference",
        "seal_transient": "model_inference",
        "skill_catalog": "model_inference",
        "skill_read": "model_inference",
        "web_search": "web_search",
    }[operation]
    if (
        value["schema_id"]
        != (
            "agent.run.sequential.callback_error.v2"
            if operation in _FUNCTION_TOOL_OPERATIONS
            else "agent.run.sequential.callback_error.v1"
        )
        or type(value["schema_version"]) is not int
        or value["schema_version"] != (2 if operation in _FUNCTION_TOOL_OPERATIONS else 1)
        or value["role"] != expected_role
        or value["reason"] not in _CALLBACK_ERROR_REASONS
    ):
        raise ValueError("sequential agent worker callback error is invalid.")


def _object(value: Any, fields: frozenset[str] | None, label: str) -> dict[str, Any]:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ValueError(f"sequential agent worker {label} is invalid.") from exc
    if type(compatible) is not dict or (fields is not None and set(compatible) != fields):
        raise ValueError(f"sequential agent worker {label} is invalid.")
    return compatible


def _freeze_object(value: Any) -> Mapping[str, Any]:
    return freeze_json_like(_object(value, None, "object"))


def _require_text(field_name: str, value: Any) -> str:
    if type(value) is not str or not value or value != value.strip() or len(value.encode()) > 8192:
        raise ValueError(f"sequential agent worker {field_name} is invalid.")
    return value


def _require_sha256(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise ValueError(f"sequential agent worker {field_name} is invalid.")
    return value


def _require_positive_integer(field_name: str, value: Any) -> int:
    if type(value) is not int or not 1 <= value <= (1 << 63) - 1:
        raise ValueError(f"sequential agent worker {field_name} is invalid.")
    return value


def _require_canonical_size(value: Any, *, maximum: int, label: str) -> None:
    if len(canonical_json_bytes(value)) > maximum:
        raise ValueError(f"sequential agent worker {label} is out of bounds.")
