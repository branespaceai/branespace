"""Provider-free results for the private ADR-123 Sub-goal-1 coordinator."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import InitVar, dataclass, field
from typing import Any, NoReturn

from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialCancellationResult,
    SequentialCancellationRevocationCustody,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialTerminalizationResult,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SequentialMemoryObservationResult,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunNativeImageArtifactDrafts,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

_EXECUTION_STATES = frozenset(
    {
        "cancelled",
        "failed",
        "outcome_unknown",
        "succeeded",
        "unavailable",
    }
)


@dataclass(frozen=True, slots=True, repr=False)
class SequentialAgentRunExecutionResult:
    """One transient, metadata-safe result from the internal coordinator.

    Provider output exists only on the successful branch and remains transient.
    Durable lifecycle and observation evidence are retained as their already
    sanitized application values.
    """

    state: str
    reason_code: str
    job_id: str
    run_id: str
    response: Mapping[str, Any] | None = field(default=None, repr=False)
    terminalization: SequentialTerminalizationResult | None = field(
        default=None,
        repr=False,
    )
    observation: SequentialMemoryObservationResult | None = field(
        default=None,
        repr=False,
    )
    generated_artifacts: AgentRunNativeImageArtifactDrafts = field(
        default_factory=AgentRunNativeImageArtifactDrafts,
        repr=False,
    )
    _cancellation_continuation: SequentialCancellationResult | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    _response_construction_destination: InitVar[object | None] = None
    reported_tool_error_invocation_id: str | None = None

    def __post_init__(self, _response_construction_destination: object | None) -> None:
        if self.state not in _EXECUTION_STATES:
            raise ValueError("sequential agent execution state is invalid.")
        if type(self.reason_code) is not str or not self.reason_code:
            raise ValueError("sequential agent execution reason is invalid.")
        if self.reported_tool_error_invocation_id is not None and (
            self.state != "outcome_unknown"
            or type(self.reported_tool_error_invocation_id) is not str
        ):
            raise ValueError("A remote tool error diagnostic requires an uncertain invocation.")
        for field_name in ("job_id", "run_id"):
            value = getattr(self, field_name)
            if type(value) is not str or not value:
                raise ValueError(f"{field_name} is invalid.")
        if self.response is not None:
            if self.state != "succeeded":
                raise ValueError("only successful execution may return provider output.")
            object.__setattr__(self, "response", freeze_json_like(self.response))
        generated_artifacts = self.generated_artifacts
        if type(generated_artifacts) is not AgentRunNativeImageArtifactDrafts:
            raise ValueError("generated image artifact provenance is invalid.")
        if generated_artifacts and self.state != "succeeded":
            raise ValueError("only successful execution may retain generated artifacts.")
        object.__setattr__(self, "generated_artifacts", generated_artifacts)
        retained_cancellation = self._cancellation_continuation
        if retained_cancellation is not None and (
            self.state != "outcome_unknown"
            or type(retained_cancellation) is not SequentialCancellationResult
            or retained_cancellation.state != "cancellation_in_progress"
            or retained_cancellation.reason_code != "owner_continuation_required"
            or type(retained_cancellation.revocation_custody)
            is not SequentialCancellationRevocationCustody
        ):
            raise ValueError("retained cancellation continuation is invalid.")
        if self.state in {"succeeded", "failed", "cancelled"}:
            terminal = self.terminalization
            expected_terminal_state = {
                "succeeded": "succeeded",
                "failed": "failed",
                "cancelled": "cancelled",
            }[self.state]
            if (
                type(terminal) is not SequentialTerminalizationResult
                or terminal.state != expected_terminal_state
            ):
                raise ValueError("known execution outcome lacks exact terminalization.")
            if (
                type(self.observation) is not SequentialMemoryObservationResult
                or self.observation.coordination_state not in {"disabled", "recorded"}
            ):
                raise ValueError("known execution outcome lacks its observation lane.")
        else:
            terminal = self.terminalization
            observation = self.observation
            if terminal is not None and terminal.state in {"succeeded", "failed", "cancelled"}:
                expected_agent_terminal = {
                    "succeeded": "completed",
                    "failed": "failed",
                    "cancelled": "cancelled",
                }[terminal.state]
                if self.state == "unavailable" and (
                    type(observation) is not SequentialMemoryObservationResult
                    or observation.agent_terminal_state != expected_agent_terminal
                    or observation.coordination_state != "unavailable"
                ):
                    raise ValueError(
                        "post-terminal unavailability lacks rollback-proven observation evidence."
                    )
                if (
                    self.state == "outcome_unknown"
                    and observation is not None
                    and (
                        observation.agent_terminal_state != expected_agent_terminal
                        or observation.coordination_state != "outcome_unknown"
                    )
                ):
                    raise ValueError("post-terminal coordination has invalid observation evidence.")
            elif observation is not None and (
                observation.agent_terminal_state != "outcome_unknown"
            ):
                raise ValueError("nonterminal execution has an invalid observation lane.")
        if _response_construction_destination is not None:
            from ...construction.production.coordinator_result_handoff import (
                _deposit_sequential_response_construction_coordinator_result,
            )

            _deposit_sequential_response_construction_coordinator_result(
                _response_construction_destination,
                self,
            )

    def __repr__(self) -> str:
        return (
            "SequentialAgentRunExecutionResult("
            f"state={self.state!r}, reason_code={self.reason_code!r}, "
            f"job_id={self.job_id!r}, run_id={self.run_id!r}, "
            "response=<transient>, terminalization=<evidence>, "
            "observation=<evidence>, generated_artifacts=<transient>, "
            "cancellation=<private>)"
        )

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential agent execution result is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("sequential agent execution result is nonserializable.")


__all__ = ["SequentialAgentRunExecutionResult"]
