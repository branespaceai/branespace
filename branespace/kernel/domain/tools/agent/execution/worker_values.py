"""Identity-only selectors and bounded safe values for the v2 worker boundary."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, NoReturn, final

from branespace.kernel.domain.models.model_inference_tools import ModelAssistantOutput
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.definitions import (
    AgentToolDefinition,
    validate_tool_definitions,
)
from branespace.kernel.domain.tools.agent.execution.exchange import (
    TOOL_DIAGNOSTIC_CODES,
    ModelToolObservationFrame,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    parse_bounded_json,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
    require_correlation_id,
    require_tool_alias,
)

TOOL_OBSERVATION_SCHEMA_ID = "agent.run.sequential.tool_observation.v1"
LOCAL_STORAGE_BUSY_BEFORE_DISPATCH = "local_storage_busy_before_dispatch"
_WORKER_DIAGNOSTIC_CODES = TOOL_DIAGNOSTIC_CODES | {LOCAL_STORAGE_BUSY_BEFORE_DISPATCH}
_OBSERVATION_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "model_call_id",
        "tool_alias",
        "settlement",
        "failure_kind",
        "effect_certainty",
        "stage",
        "recovery",
        "diagnostic_code",
    }
)
_FAILURES = {
    "rejected": "rejected",
    "unavailable": "unavailable",
    "user_action_required": "unavailable",
    "provider_failed": "failed",
    "response_invalid": "failed",
}
_STAGES = {
    "proposal": "proposal",
    "binding": "admission",
    "authorization": "admission",
    "connection": "admission",
    "dispatch": "dispatch",
    "response": "response",
}
_RECOVERIES = {
    "repair_arguments": "repair",
    "engine_may_replan": "continue",
    "tool_disabled_for_run": "disable_tool",
    "user_action_required": "disable_tool",
    "stop": "stop",
}


class _IdentityHandle:
    __slots__ = ()

    def __repr__(self) -> str:
        return "<opaque Agent tool handle>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        raise TypeError("tool_handle_is_identity_only")

    def __copy__(self) -> NoReturn:
        raise TypeError("tool_handle_is_identity_only")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        raise TypeError("tool_handle_is_identity_only")

    def __reduce__(self) -> NoReturn:
        raise TypeError("tool_handle_is_nonserializable")


@final
class ToolHandle(_IdentityHandle):
    __slots__ = ()


@final
class ToolProposalHandle(_IdentityHandle):
    __slots__ = ()


@final
class ToolResultHandle(_IdentityHandle):
    __slots__ = ()


@final
class ToolTranscriptHandle(_IdentityHandle):
    __slots__ = ()


@dataclass(frozen=True, slots=True, repr=False)
class BoundToolDefinition:
    handle: ToolHandle
    definition: AgentToolDefinition

    def __post_init__(self) -> None:
        if type(self.handle) is not ToolHandle or type(self.definition) is not AgentToolDefinition:
            raise AgentToolContractValidationError("tool_definition_invalid")


@dataclass(frozen=True, slots=True, repr=False)
class ValidatedToolProposal:
    handle: ToolProposalHandle
    tool: ToolHandle
    arguments: Mapping[str, Any]

    def __post_init__(self) -> None:
        if type(self.handle) is not ToolProposalHandle or type(self.tool) is not ToolHandle:
            raise AgentToolContractValidationError("tool_proposal_invalid")
        arguments = bounded_json_value(self.arguments)
        if not isinstance(arguments, Mapping):
            raise AgentToolContractValidationError("tool_proposal_invalid")
        object.__setattr__(self, "arguments", arguments)


@dataclass(frozen=True, slots=True)
class ToolObservation:
    """Known settlement metadata. Possible external uncertainty has no value here."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=4096)
        if not isinstance(value, Mapping) or set(value) != _OBSERVATION_FIELDS:
            raise AgentToolContractValidationError("invalid_worker_tool_observation")
        if (
            value["schema_id"] != TOOL_OBSERVATION_SCHEMA_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
        ):
            raise AgentToolContractValidationError("invalid_worker_tool_observation")
        require_correlation_id(value["model_call_id"])
        for name, allowed in (
            ("settlement", {"succeeded", "failed"}),
            ("effect_certainty", {"no_effect", "confirmed"}),
            ("stage", _STAGES),
            ("recovery", _RECOVERIES),
        ):
            if not isinstance(value[name], str) or value[name] not in allowed:
                raise AgentToolContractValidationError("invalid_worker_tool_observation")
        if value["settlement"] == "succeeded":
            require_tool_alias(value["tool_alias"])
            if (
                value["failure_kind"] is not None
                or value["diagnostic_code"] is not None
                or value["stage"] != "response"
                or value["recovery"] != "engine_may_replan"
            ):
                raise AgentToolContractValidationError("invalid_worker_tool_observation")
        else:
            if (
                not isinstance(value["failure_kind"], str)
                or value["failure_kind"] not in _FAILURES
                or not isinstance(value["diagnostic_code"], str)
                or value["diagnostic_code"] not in _WORKER_DIAGNOSTIC_CODES
            ):
                raise AgentToolContractValidationError("invalid_worker_tool_observation")
            if value["diagnostic_code"] == LOCAL_STORAGE_BUSY_BEFORE_DISPATCH and (
                value["failure_kind"],
                value["effect_certainty"],
                value["stage"],
                value["recovery"],
            ) != ("unavailable", "no_effect", "dispatch", "tool_disabled_for_run"):
                raise AgentToolContractValidationError("invalid_worker_tool_observation")
            self._model_frame(value)
        object.__setattr__(self, "payload", value)

    @staticmethod
    def _model_frame(value: Mapping[str, Any]) -> ModelToolObservationFrame:
        return ModelToolObservationFrame(
            {
                "schema_version": 1,
                "model_call_id": value["model_call_id"],
                "tool_alias": value["tool_alias"],
                "settlement": "failed",
                "failure_kind": _FAILURES[value["failure_kind"]],
                "effect_certainty": "confirmed_effect"
                if value["effect_certainty"] == "confirmed"
                else "no_effect",
                "stage": _STAGES[value["stage"]],
                "recovery": _RECOVERIES[value["recovery"]],
                # The model exchange's v1 vocabulary is pinned by installed model providers.
                "diagnostic_code": "dispatch_not_started"
                if value["diagnostic_code"] == LOCAL_STORAGE_BUSY_BEFORE_DISPATCH
                else value["diagnostic_code"],
            }
        )

    def to_model_frame(self) -> ModelToolObservationFrame:
        if self.payload["settlement"] != "failed":
            raise AgentToolContractValidationError("successful_tool_material_is_private")
        return self._model_frame(self.payload)

    @classmethod
    def proposal_rejection(cls, frame: ModelToolObservationFrame) -> ToolObservation:
        if type(frame) is not ModelToolObservationFrame or frame.payload["stage"] != "proposal":
            raise AgentToolContractValidationError("invalid_worker_tool_observation")
        return cls(
            dict(frame.payload)
            | {
                "schema_id": TOOL_OBSERVATION_SCHEMA_ID,
                "recovery": {
                    "repair": "repair_arguments",
                    "continue": "engine_may_replan",
                    "disable_tool": "tool_disabled_for_run",
                    "stop": "stop",
                }[frame.payload["recovery"]],
            }
        )


@dataclass(frozen=True, slots=True, repr=False)
class ToolModelCallbackResult:
    result: ModelAssistantOutput | ValidatedToolProposal | ToolObservation
    transcript: ToolTranscriptHandle

    def __post_init__(self) -> None:
        if type(self.transcript) is not ToolTranscriptHandle or type(self.result) not in (
            ModelAssistantOutput,
            ValidatedToolProposal,
            ToolObservation,
        ):
            raise AgentToolContractValidationError("invalid_worker_tool_model_result")
        if type(self.result) is ToolObservation and self.result.payload["stage"] != "proposal":
            raise AgentToolContractValidationError("invalid_worker_tool_model_result")


@dataclass(frozen=True, slots=True, repr=False)
class ToolInvocationResult:
    observation: ToolObservation
    result: ToolResultHandle | None
    transcript: ToolTranscriptHandle

    def __post_init__(self) -> None:
        if (
            type(self.observation) is not ToolObservation
            or type(self.transcript) is not ToolTranscriptHandle
        ):
            raise AgentToolContractValidationError("invalid_worker_tool_result")
        succeeded = self.observation.payload["settlement"] == "succeeded"
        if (succeeded and type(self.result) is not ToolResultHandle) or (
            not succeeded and self.result is not None
        ):
            raise AgentToolContractValidationError("invalid_worker_tool_result")


def worker_tool_ordinal(value: Any, maximum: int = 32) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise AgentToolContractValidationError("invalid_worker_tool_ordinal")
    return value


def _wire_frame(value: Any, *, fields: set[str], schema_id: str, version: int) -> Mapping[str, Any]:
    frame = bounded_json_value(value, maximum_bytes=524_288)
    if (
        not isinstance(frame, Mapping)
        or set(frame) != fields | {"schema_id", "schema_version"}
        or frame["schema_id"] != schema_id
        or type(frame["schema_version"]) is not int
        or frame["schema_version"] != version
    ):
        raise AgentToolContractValidationError("invalid_worker_tool_frame")
    return frame


def _wire_arguments(value: Mapping[str, Any], definitions: Any) -> None:
    tools = validate_tool_definitions(definitions)
    ordinal = worker_tool_ordinal(value["tool_ordinal"], len(tools))
    schema = AgentToolArgumentsSchema.from_canonical_json(
        tools[ordinal - 1]["arguments_schema_canonical_json"]
    )
    schema.validate_arguments(
        parse_bounded_json(value["arguments_canonical_json"], require_canonical=True)
    )


def validate_worker_tool_request(value: Any, definitions: Any) -> Mapping[str, Any]:
    frame = _wire_frame(
        value,
        schema_id="agent.run.tool_use.request.v1",
        version=1,
        fields={"proposal_ordinal", "tool_ordinal", "arguments_canonical_json"},
    )
    worker_tool_ordinal(frame["proposal_ordinal"])
    _wire_arguments(frame, definitions)
    return frame


def validate_worker_tool_response(value: Any) -> Mapping[str, Any]:
    frame = _wire_frame(
        value,
        schema_id="agent.run.tool_use.response.v1",
        version=1,
        fields={"proposal_ordinal", "observation", "result_ordinal", "transcript_ordinal"},
    )
    worker_tool_ordinal(frame["proposal_ordinal"])
    worker_tool_ordinal(frame["transcript_ordinal"], 1)
    observation = ToolObservation(frame["observation"])
    if observation.payload["settlement"] == "succeeded":
        worker_tool_ordinal(frame["result_ordinal"])
    elif frame["result_ordinal"] is not None:
        raise AgentToolContractValidationError("invalid_worker_tool_result")
    return frame


def validate_worker_tool_model_response(value: Any, definitions: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise AgentToolContractValidationError("invalid_worker_tool_model_result")
    kind = value.get("response_kind")
    variants = {
        "assistant": {"assistant_text", "stop_reason"},
        "tool_proposal": {
            "proposal_ordinal",
            "tool_ordinal",
            "model_call_id",
            "arguments_canonical_json",
        },
        "rejected": {"proposal_ordinal", "observation"},
    }
    if not isinstance(kind, str) or kind not in variants:
        raise AgentToolContractValidationError("invalid_worker_tool_model_result")
    frame = _wire_frame(
        value,
        schema_id="agent.run.sequential.model_callback_result.v2",
        version=2,
        fields={"response_kind", "transcript_ordinal"} | variants[kind],
    )
    worker_tool_ordinal(frame["transcript_ordinal"], 1)
    if kind == "assistant":
        ModelAssistantOutput(frame["assistant_text"], frame["stop_reason"])
    else:
        worker_tool_ordinal(frame["proposal_ordinal"])
        if kind == "tool_proposal":
            require_correlation_id(frame["model_call_id"])
            _wire_arguments(frame, definitions)
        else:
            observation = ToolObservation(frame["observation"])
            if (
                observation.payload["stage"] != "proposal"
                or observation.payload["settlement"] != "failed"
            ):
                raise AgentToolContractValidationError("invalid_worker_tool_model_result")
    return frame
