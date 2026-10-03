"""Child-side v2 facade over the existing guarded sequential worker transport."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, final

from branespace.app.runtime.agent_worker.context import (
    _AgentRunSequentialWorkerContext,
    _ContextProtocolViolation,
    _freeze_computer_plan,
    _freeze_generation,
    _freeze_request,
    _freeze_settings,
)
from branespace.app.services.agents.tools.execution.protocol import (
    OPERATION_CALLBACKS,
    operation_proposal_from_frame,
    require_operation_callback,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.skills.skill_resources import validate_skill_result
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    ComputerArtifactAcquisitionRequest,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    HISTORICAL_MAXIMUM_MODEL_ROUNDS,
    AgentRunPolicy,
)
from branespace.kernel.domain.models.model_inference_tools import ModelAssistantOutput
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.definitions import (
    AgentToolDefinition,
    tool_definition_set_digest,
    validate_tool_definitions,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition import (
    COMPUTER_ARTIFACT_CALLBACK_ERROR_SCHEMA_ID,
    ComputerArtifactAcquisitionCallbackError,
    ComputerArtifactAcquisitionResult,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    BoundToolDefinition,
    ToolHandle,
    ToolInvocationResult,
    ToolModelCallbackResult,
    ToolObservation,
    ToolProposalHandle,
    ToolResultHandle,
    ToolTranscriptHandle,
    ValidatedToolProposal,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    parse_bounded_json,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
)
from branespace.plugin_api.runtime.agent_tool_execution_context_v1.unified import (
    UnifiedToolModelCallbackResult,
)

# Retained private callers omit this metadata; explicit values never use a fallback.


def _build_function_tool_worker_context(
    *,
    request: Any,
    execution_profile: str,
    binding_digest: str,
    memory_mode: str,
    plugin_settings: Any,
    computer_plan: Any,
    exchange: Any,
    tool_definitions: Any,
    tool_binding_set_digest: str,
    image_generation_available: bool = False,
    web_search_available: bool = False,
    computer_artifact_acquisition_available: bool = False,
    maximum_model_rounds: Any = HISTORICAL_MAXIMUM_MODEL_ROUNDS,
):
    frozen_request = _freeze_request(request)
    return frozen_request, _AgentRunFunctionToolWorkerContext(
        request=frozen_request,
        execution_profile=execution_profile,
        binding_digest=binding_digest,
        memory_mode=memory_mode,
        plugin_settings=_freeze_settings(plugin_settings),
        computer_plan=_freeze_computer_plan(computer_plan),
        exchange=exchange,
        image_generation_available=image_generation_available,
        web_search_available=web_search_available,
        computer_artifact_acquisition_available=computer_artifact_acquisition_available,
        tool_definitions=tool_definitions,
        tool_binding_set_digest=tool_binding_set_digest,
        maximum_model_rounds=maximum_model_rounds,
    )


def _fields(value: Any, fields: set[str]) -> Mapping[str, Any]:
    closed = bounded_json_value(value, maximum_bytes=524_288)
    if not isinstance(closed, Mapping) or set(closed) != fields:
        raise _ContextProtocolViolation("function tool frame is invalid.")
    return closed


def _ordinal(value: Any, maximum: int = 32) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise _ContextProtocolViolation("function tool ordinal is invalid.")
    return value


@final
class _AgentRunFunctionToolWorkerContext(_AgentRunSequentialWorkerContext):
    __slots__ = (
        "_definitions",
        "_tool_ordinals",
        "_pending_tool",
        "_function_handles",
        "_transcript_handle",
        "_model_call_count",
        "_maximum_model_rounds",
        "_last_proposal_ordinal",
        "_last_result_ordinal",
        "_tool_definition_digest",
        "_tools_stopped",
        "_computer_artifact_acquisition_available",
        "_pending_operation",
        "_operation_correlations",
        "_skill_ids",
    )
    _allowed_profiles = AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    _native_tool_profiles = AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES

    @property
    def schema_id(self) -> str:
        return "agent.run.sequential.provider_context.v2"

    @property
    def schema_version(self) -> int:
        return 2

    def __init__(
        self,
        *,
        tool_definitions: Any,
        tool_binding_set_digest: str,
        maximum_model_rounds: Any,
        computer_artifact_acquisition_available: bool = False,
        **values: Any,
    ) -> None:
        if type(computer_artifact_acquisition_available) is not bool or (
            computer_artifact_acquisition_available
            and values.get("execution_profile")
            not in (
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
                INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
                UNIFIED_FUNCTION_TOOLS_PROFILE,
            )
        ):
            raise _ContextProtocolViolation("computer artifact acquisition is unavailable.")
        maximum_model_rounds = AgentRunPolicy(
            maximum_model_rounds=maximum_model_rounds
        ).maximum_model_rounds
        definitions = validate_tool_definitions(tool_definitions)
        require_digest(tool_binding_set_digest)
        super().__init__(**values)
        bound = tuple(
            BoundToolDefinition(ToolHandle(), AgentToolDefinition(item)) for item in definitions
        )
        object.__setattr__(self, "_definitions", bound)
        object.__setattr__(
            self, "_tool_ordinals", {item.handle: ordinal for ordinal, item in enumerate(bound, 1)}
        )
        object.__setattr__(self, "_function_handles", set())
        object.__setattr__(self, "_transcript_handle", ToolTranscriptHandle())
        object.__setattr__(self, "_pending_tool", None)
        object.__setattr__(self, "_pending_operation", None)
        object.__setattr__(self, "_operation_correlations", set())
        object.__setattr__(self, "_skill_ids", frozenset())
        object.__setattr__(self, "_model_call_count", 0)
        object.__setattr__(self, "_maximum_model_rounds", maximum_model_rounds)
        object.__setattr__(self, "_last_proposal_ordinal", 0)
        object.__setattr__(self, "_last_result_ordinal", 0)
        object.__setattr__(self, "_tools_stopped", False)
        object.__setattr__(
            self,
            "_computer_artifact_acquisition_available",
            computer_artifact_acquisition_available,
        )
        object.__setattr__(
            self,
            "_tool_definition_digest",
            tool_definition_set_digest(tool_binding_set_digest, definitions),
        )

    @property
    def maximum_model_rounds(self) -> int:
        return self._maximum_model_rounds

    @property
    def computer_artifact_acquisition_available(self) -> bool:
        return self._computer_artifact_acquisition_available

    def acquire_computer_artifact(self, request, /):
        def operation():
            if not self.computer_artifact_acquisition_available:
                raise _ContextProtocolViolation("computer artifact acquisition is unavailable.")
            selected = ComputerArtifactAcquisitionRequest.from_payload(request)
            result = self._exchange_once(
                "computer_artifact_acquisition", {"request": selected.payload}
            )
            if result.get("schema_id") == COMPUTER_ARTIFACT_CALLBACK_ERROR_SCHEMA_ID:
                ComputerArtifactAcquisitionCallbackError(result)
                raise _ContextProtocolViolation("computer artifact acquisition failed.")
            return ComputerArtifactAcquisitionResult(result).payload

        return self._perform(operation, callback=True)

    @property
    def tool_definitions(self) -> tuple[BoundToolDefinition, ...]:
        with self._lock:
            if self._state != "active":
                raise RuntimeError("agent callback failed.")
            return self._definitions

    @property
    def tool_definition_set_digest(self) -> str:
        return self._tool_definition_digest

    def invoke_bound_model_inference(self, *, layout, generation):
        def reject():
            raise _ContextProtocolViolation("function tools require the v2 model callback.")

        return self._perform(reject, callback=True)

    def _exchange_once(self, operation, body):
        unified = self.execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE
        operation_callback = unified and operation in OPERATION_CALLBACKS
        if operation_callback:
            if self._tools_stopped or self._pending_tool is not None:
                raise _ContextProtocolViolation("function tool continuation is unavailable.")
            if not (operation == "skill_read" and self._model_call_count == 0):
                if self._pending_operation is None:
                    raise _ContextProtocolViolation("unified operation proposal is missing.")
                require_operation_callback(self._pending_operation, operation, body)
        if operation in (
            "computer_execution",
            "image_generation",
            "web_search",
            "memory_recall",
            "computer_artifact_acquisition",
        ) and (
            self._tools_stopped
            or self._pending_tool is not None
            or (self._pending_operation is not None and not operation_callback)
        ):
            raise _ContextProtocolViolation("function tool continuation is unavailable.")
        result = super()._exchange_once(operation, body)
        if unified and operation == "skill_catalog":
            validate_skill_result(operation, result)
            object.__setattr__(
                self, "_skill_ids", frozenset(item["id"] for item in result["skills"])
            )
        if operation_callback:
            object.__setattr__(self, "_pending_operation", None)
        return result

    def invoke_bound_tool_model_inference(self, *, layout, generation, transcript=None):
        return self._invoke_tool_model(
            "tool_model_inference", layout=layout, generation=generation, transcript=transcript
        )

    def invoke_bound_composed_tool_model_inference(self, *, layout, generation, transcript=None):
        return self._invoke_tool_model(
            "tool_model_composed_inference",
            layout=layout,
            generation=generation,
            transcript=transcript,
        )

    def invoke_bound_instruction_tool_model_inference(
        self, *, instructions, layout, generation, transcript=None
    ):
        return self._invoke_tool_model(
            "tool_model_instruction_inference",
            instructions=instructions,
            layout=layout,
            generation=generation,
            transcript=transcript,
        )

    def _invoke_tool_model(
        self, operation_name, *, layout, generation, transcript, instructions=None
    ):
        def operation():
            instruction_call = operation_name == "tool_model_instruction_inference"
            if instruction_call != (
                self.execution_profile
                in (INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE, UNIFIED_FUNCTION_TOOLS_PROFILE)
            ):
                raise _ContextProtocolViolation("function tool model profile is invalid.")
            if (
                self._pending_tool is not None
                or self._pending_operation is not None
                or self._model_call_count >= self._maximum_model_rounds
            ):
                raise _ContextProtocolViolation("function tool model ordering is invalid.")
            if (self._model_call_count == 0 and transcript is not None) or (
                self._model_call_count > 0 and transcript is not self._transcript_handle
            ):
                raise _ContextProtocolViolation("function tool transcript is invalid.")
            selected = self._validate_layout(layout)
            payload = {
                "layout": selected,
                "generation": _freeze_generation(generation),
                "transcript_ordinal": None if transcript is None else 1,
            }
            if instruction_call:
                instruction_refs = self._validate_layout(instructions)
                if any(item["kind"] != "transient" for item in instruction_refs) or any(
                    handle in layout for handle in instructions
                ):
                    raise _ContextProtocolViolation("model instruction handles are invalid.")
                payload["instructions"] = instruction_refs
            result = self._exchange_once(operation_name, payload)
            self._raise_for_function_callback_error(result, operation_name)
            decoded = self._model_result(result)
            object.__setattr__(self, "_model_call_count", self._model_call_count + 1)
            return decoded

        return self._perform(operation, callback=True)

    def invoke_bound_tool(self, *, proposal, tool, arguments):
        def operation():
            pending = self._pending_tool
            if (
                pending is None
                or self._pending_operation is not None
                or self._tools_stopped
                or type(proposal) is not ToolProposalHandle
                or type(tool) is not ToolHandle
            ):
                raise _ContextProtocolViolation("function tool proposal is unavailable.")
            admitted, ordinal, call = pending
            if (
                proposal is not admitted.handle
                or tool is not admitted.tool
                or tool not in self._tool_ordinals
            ):
                raise _ContextProtocolViolation("function tool proposal is invalid.")
            definition = self._definitions[self._tool_ordinals[tool] - 1].definition
            schema = AgentToolArgumentsSchema.from_canonical_json(
                definition.payload["arguments_schema_canonical_json"]
            )
            checked = schema.validate_arguments(arguments)
            if checked != admitted.arguments:
                raise _ContextProtocolViolation("function tool arguments were substituted.")
            result = self._exchange_once(
                "tool_use",
                {
                    "schema_id": "agent.run.tool_use.request.v1",
                    "schema_version": 1,
                    "proposal_ordinal": ordinal,
                    "tool_ordinal": self._tool_ordinals[tool],
                    "arguments_canonical_json": canonical_json_bytes(checked).decode("utf-8"),
                },
            )
            self._raise_for_function_callback_error(result, "tool_use")
            value = _fields(
                result,
                {
                    "schema_id",
                    "schema_version",
                    "proposal_ordinal",
                    "observation",
                    "result_ordinal",
                    "transcript_ordinal",
                },
            )
            if (
                value["schema_id"] != "agent.run.tool_use.response.v1"
                or type(value["schema_version"]) is not int
                or value["schema_version"] != 1
                or _ordinal(value["proposal_ordinal"]) != ordinal
                or _ordinal(value["transcript_ordinal"], 1) != 1
            ):
                raise _ContextProtocolViolation("function tool result is invalid.")
            observation = ToolObservation(value["observation"])
            if (observation.payload["model_call_id"], observation.payload["tool_alias"]) != (
                call,
                definition.payload["tool_alias"],
            ):
                raise _ContextProtocolViolation("function tool correlation is invalid.")
            handle = None
            if observation.payload["settlement"] == "succeeded":
                if _ordinal(value["result_ordinal"]) != self._last_result_ordinal + 1:
                    raise _ContextProtocolViolation("function tool result ordinal is invalid.")
                object.__setattr__(self, "_last_result_ordinal", value["result_ordinal"])
                handle = ToolResultHandle()
                self._function_handles.add(handle)
            elif value["result_ordinal"] is not None:
                raise _ContextProtocolViolation("failed function tool has result material.")
            if observation.payload["recovery"] == "stop":
                object.__setattr__(self, "_tools_stopped", True)
            object.__setattr__(self, "_pending_tool", None)
            self._function_handles.discard(proposal)
            return ToolInvocationResult(observation, handle, self._transcript_handle)

        return self._perform(operation, callback=True)

    def _model_result(
        self, result: Any
    ) -> ToolModelCallbackResult | UnifiedToolModelCallbackResult:
        common = {"schema_id", "schema_version", "response_kind", "transcript_ordinal"}
        kind = result.get("response_kind")
        unified = self.execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE
        if kind == "operation_proposal":
            if not unified or self._tools_stopped:
                raise _ContextProtocolViolation("unified operation proposal is unavailable.")
            proposal = operation_proposal_from_frame(result)
            available = {
                "computer.execute": self.computer_plan["allowance_total"] > 0,
                "image.generate": self.image_generation_available,
                "web.search": self.web_search_available,
                "computer.acquire_artifact": self.computer_artifact_acquisition_available,
                "skill.read": proposal.arguments.get("skill_id") in self._skill_ids,
            }
            if (
                not available[proposal.operation]
                or proposal.model_call_id in self._operation_correlations
            ):
                raise _ContextProtocolViolation("unified operation proposal is unavailable.")
            self._operation_correlations.add(proposal.model_call_id)
            object.__setattr__(self, "_pending_operation", proposal)
            return UnifiedToolModelCallbackResult(proposal, self._transcript_handle)
        fields = {
            "assistant": {"assistant_text", "stop_reason"},
            "tool_proposal": {
                "proposal_ordinal",
                "tool_ordinal",
                "model_call_id",
                "arguments_canonical_json",
            },
            "rejected": {"proposal_ordinal", "observation"},
        }
        if not isinstance(kind, str) or kind not in fields:
            raise _ContextProtocolViolation("function tool model result is invalid.")
        value = _fields(result, common | fields[kind])
        if (
            value["schema_id"] != "agent.run.sequential.model_callback_result.v2"
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 2
            or _ordinal(value["transcript_ordinal"], 1) != 1
        ):
            raise _ContextProtocolViolation("function tool model result version is invalid.")
        if kind == "assistant":
            output = ModelAssistantOutput(value["assistant_text"], value["stop_reason"])
        else:
            ordinal = _ordinal(value["proposal_ordinal"])
            if ordinal != self._last_proposal_ordinal + 1:
                raise _ContextProtocolViolation("function tool proposal ordinal is invalid.")
            object.__setattr__(self, "_last_proposal_ordinal", ordinal)
            if kind == "rejected":
                output = ToolObservation(value["observation"])
                if unified:
                    call = output.payload["model_call_id"]
                    if call in self._operation_correlations:
                        raise _ContextProtocolViolation("function tool correlation was reused.")
                    self._operation_correlations.add(call)
                if output.payload["recovery"] == "stop":
                    object.__setattr__(self, "_tools_stopped", True)
            else:
                if self._tools_stopped:
                    raise _ContextProtocolViolation("function tools have stopped.")
                tool_ordinal = _ordinal(value["tool_ordinal"], len(self._definitions))
                tool = self._definitions[tool_ordinal - 1]
                arguments = parse_bounded_json(
                    value["arguments_canonical_json"], require_canonical=True
                )
                schema = AgentToolArgumentsSchema.from_canonical_json(
                    tool.definition.payload["arguments_schema_canonical_json"]
                )
                output = ValidatedToolProposal(
                    ToolProposalHandle(), tool.handle, schema.validate_arguments(arguments)
                )
                call = require_correlation_id(value["model_call_id"])
                if unified:
                    if call in self._operation_correlations:
                        raise _ContextProtocolViolation("function tool correlation was reused.")
                    self._operation_correlations.add(call)
                self._function_handles.add(output.handle)
                object.__setattr__(self, "_pending_tool", (output, ordinal, call))
        wrapper = UnifiedToolModelCallbackResult if unified else ToolModelCallbackResult
        return wrapper(output, self._transcript_handle)

    def _raise_for_function_callback_error(self, value: Mapping[str, Any], role: str) -> None:
        if value.get("schema_id") == "agent.run.sequential.callback_error.v2":
            # A v2 error is never a recoverable tool settlement.
            _fields(value, {"schema_id", "schema_version", "role", "reason"})
            raise _ContextProtocolViolation("function tool callback integrity failed.")
        self._raise_for_callback_error(dict(value), role=role)

    def _erase_function_handles(self) -> None:
        self._tool_ordinals.clear()
        self._function_handles.clear()
        object.__setattr__(self, "_definitions", ())
        object.__setattr__(self, "_pending_tool", None)
        object.__setattr__(self, "_pending_operation", None)
        self._operation_correlations.clear()
        object.__setattr__(self, "_skill_ids", frozenset())

    def _revoke_locked(self) -> None:
        super()._revoke_locked()
        self._erase_function_handles()

    def _freeze_after_handler_return(self):
        with self._lock:
            if (
                self.execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE
                and self._pending_operation is not None
            ):
                self._revoke_locked()
                raise _ContextProtocolViolation("unified operation proposal was not consumed.")
        snapshot = super()._freeze_after_handler_return()
        self._erase_function_handles()
        return snapshot
