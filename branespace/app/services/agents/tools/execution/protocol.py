"""Parent-side finite IPC sequencing; this state cannot authorize an effect."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.governance.agent_run_policy import (
    HISTORICAL_MAXIMUM_MODEL_ROUNDS,
    AgentRunPolicy,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import validate_tool_definitions
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    validate_worker_tool_model_response,
    validate_worker_tool_request,
    validate_worker_tool_response,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    parse_bounded_json,
)
from branespace.plugin_api.runtime.agent_tool_execution_context_v1.unified import (
    ValidatedOperationProposal,
)

OPERATION_CALLBACKS = {
    "computer_execution": "computer.execute",
    "image_generation": "image.generate",
    "web_search": "web.search",
    "computer_artifact_acquisition": "computer.acquire_artifact",
    "skill_read": "skill.read",
}
OPERATION_MODEL_FRAME_BYTES = 2 * 524_288 + 4096


def operation_proposal_from_frame(payload: Any) -> ValidatedOperationProposal:
    """Validate the additive closed frame without widening historical frames."""
    frame = bounded_json_value(payload, maximum_bytes=OPERATION_MODEL_FRAME_BYTES)
    if (
        not isinstance(frame, Mapping)
        or set(frame)
        != {
            "schema_id",
            "schema_version",
            "response_kind",
            "transcript_ordinal",
            "model_call_id",
            "operation",
            "arguments_canonical_json",
        }
        or frame["schema_id"] != "agent.run.sequential.model_callback_result.v2"
        or type(frame["schema_version"]) is not int
        or frame["schema_version"] != 2
        or frame["response_kind"] != "operation_proposal"
        or type(frame["transcript_ordinal"]) is not int
        or frame["transcript_ordinal"] != 1
    ):
        raise ValueError("unified operation model frame is invalid.")
    arguments = parse_bounded_json(
        frame["arguments_canonical_json"], maximum_bytes=524_288, require_canonical=True
    )
    return ValidatedOperationProposal(frame["operation"], arguments, frame["model_call_id"])


def require_operation_callback(
    proposal: ValidatedOperationProposal, operation: str, payload: Mapping[str, Any]
) -> None:
    expected = (
        {"request": proposal.arguments}
        if operation in ("computer_execution", "computer_artifact_acquisition")
        else proposal.arguments
    )
    if OPERATION_CALLBACKS.get(operation) != proposal.operation or payload != expected:
        raise ValueError("unified operation callback does not match its proposal.")


# Retained private callers omit this metadata; explicit values never use a fallback.


class FunctionToolProtocolState:
    def __init__(
        self,
        definitions: Any,
        *,
        maximum_model_rounds: Any = HISTORICAL_MAXIMUM_MODEL_ROUNDS,
        unified: bool = False,
    ) -> None:
        if type(unified) is not bool:
            raise ValueError("function tool protocol profile is invalid.")
        self._unified = unified
        self._maximum_model_rounds = AgentRunPolicy(
            maximum_model_rounds=maximum_model_rounds
        ).maximum_model_rounds
        self.definitions = validate_tool_definitions(definitions)
        self.model_calls = 0
        self.proposals = 0
        self.results = 0
        self.pending: Mapping[str, Any] | None = None
        self.stopped = False
        self.correlations: set[str] = set()
        self.pending_operation: ValidatedOperationProposal | None = None
        self._operation_dispatch = False

    @property
    def maximum_model_rounds(self) -> int:
        return self._maximum_model_rounds

    def admit(self, operation: str, payload: Mapping[str, Any]) -> None:
        if operation in (
            "tool_model_inference",
            "tool_model_composed_inference",
            "tool_model_instruction_inference",
        ):
            fields = {"layout", "generation", "transcript_ordinal"}
            if operation == "tool_model_instruction_inference":
                fields.add("instructions")
            if (
                set(payload) != fields
                or self.pending is not None
                or self.pending_operation is not None
                or self.model_calls >= self._maximum_model_rounds
            ):
                raise ValueError("function tool model ordering is invalid.")
            expected = None if self.model_calls == 0 else 1
            if payload["transcript_ordinal"] != expected or type(
                payload["transcript_ordinal"]
            ) is not type(expected):
                raise ValueError("function tool transcript is invalid.")
        elif operation == "tool_use":
            frame = validate_worker_tool_request(payload, self.definitions)
            if (
                self.pending is None
                or self.pending_operation is not None
                or self.stopped
                or any(
                    frame[field] != self.pending[field]
                    for field in ("proposal_ordinal", "tool_ordinal", "arguments_canonical_json")
                )
            ):
                raise ValueError("function tool proposal is invalid.")
        else:
            raise ValueError("function tool operation is invalid.")

    def close(self) -> None:
        self.pending = None
        self.pending_operation = None
        self._operation_dispatch = False
        self.correlations.clear()
        self.definitions = ()
        self.stopped = True

    def require_retained_role(self) -> None:
        if (
            self.stopped
            or self.pending is not None
            or (self.pending_operation is not None and not self._operation_dispatch)
        ):
            raise ValueError("function tool continuation is unavailable.")

    def observe_operation_model(self, payload: Mapping[str, Any]) -> None:
        if (
            not self._unified
            or self.stopped
            or self.pending is not None
            or self.pending_operation is not None
            or (self.model_calls >= self._maximum_model_rounds)
        ):
            raise ValueError("unified operation model ordering is invalid.")
        proposal = operation_proposal_from_frame(payload)
        if proposal.model_call_id in self.correlations:
            raise ValueError("function tool correlation was reused.")
        self.correlations.add(proposal.model_call_id)
        self.pending_operation = proposal
        self.model_calls += 1

    def admit_operation_callback(self, operation: str, payload: Mapping[str, Any]) -> bool:
        if (
            not self._unified
            or self.stopped
            or self.pending is not None
            or self._operation_dispatch
        ):
            raise ValueError("unified operation callback ordering is invalid.")
        if operation == "skill_read" and self.model_calls == 0 and self.pending_operation is None:
            return False  # Existing bound skill preparation precedes model proposals.
        if self.pending_operation is None:
            raise ValueError("unified operation proposal is missing.")
        require_operation_callback(self.pending_operation, operation, payload)
        self._operation_dispatch = True
        return True

    def settle_operation_callback(self) -> None:
        if not self._operation_dispatch or self.pending_operation is None:
            raise ValueError("unified operation callback is not admitted.")
        self.pending_operation = None
        self._operation_dispatch = False

    def observe(self, operation: str, payload: Mapping[str, Any]) -> None:
        if operation in (
            "tool_model_inference",
            "tool_model_composed_inference",
            "tool_model_instruction_inference",
        ):
            frame = validate_worker_tool_model_response(payload, self.definitions)
            if frame["response_kind"] != "assistant":
                if self.stopped or frame["proposal_ordinal"] != self.proposals + 1:
                    raise ValueError("function tool proposal ordering is invalid.")
                call = (
                    frame["model_call_id"]
                    if frame["response_kind"] == "tool_proposal"
                    else frame["observation"]["model_call_id"]
                )
                if call in self.correlations:
                    raise ValueError("function tool correlation was reused.")
                self.correlations.add(call)
                self.proposals += 1
                if frame["response_kind"] == "tool_proposal":
                    self.pending = frame
                elif frame["observation"]["recovery"] == "stop":
                    self.stopped = True
            self.model_calls += 1
        elif operation == "tool_use":
            frame = validate_worker_tool_response(payload)
            pending = self.pending
            if pending is None or frame["proposal_ordinal"] != pending["proposal_ordinal"]:
                raise ValueError("function tool settlement is invalid.")
            observation = frame["observation"]
            alias = self.definitions[pending["tool_ordinal"] - 1]["tool_alias"]
            if (observation["model_call_id"], observation["tool_alias"]) != (
                pending["model_call_id"],
                alias,
            ):
                raise ValueError("function tool settlement correlation is invalid.")
            if observation["settlement"] == "succeeded":
                if frame["result_ordinal"] != self.results + 1:
                    raise ValueError("function tool result ordering is invalid.")
                self.results += 1
            self.stopped = observation["recovery"] == "stop"
            self.pending = None
        else:
            raise ValueError("function tool operation is invalid.")
