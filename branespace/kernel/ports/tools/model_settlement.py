"""Exact successful model settlement in its original admitted writer."""

from dataclasses import dataclass, fields
from typing import Protocol

from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.domain.models.model_invocations import (
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.branes import Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.substrate.transactions import TransactionScope

from .model_start import _copy_start_value


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolModelSettlementCommand:
    """Conditional writes for one already-attempted successful model effect.

    Parents and the complete prefix must equal this writer's canonical facts.
    The exact five model-relation targets must be unused. No current permission
    is retained here: Context use and strict receipt validation still follow in
    this writer, and actual response delivery has its own authority boundary.
    """

    history: CoreHistoryAdmission
    job: Job
    run: Run
    prefix: tuple[Move, ...]
    actor_id: str
    intent_id: str
    started_id: str
    terminal_payload: dict
    trace_payload: dict

    def __post_init__(self):
        for field in fields(self):
            object.__setattr__(
                self, field.name, _copy_start_value(getattr(self, field.name), constructing=True)
            )
        self._validate()

    def _validate(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.job) is not Job
            or self.job.state is not JobState.RUNNING
            or type(self.run) is not Run
            or self.run.state is not RunState.RUNNING
            or self.run.job_id != self.job.id
            or type(self.prefix) is not tuple
            or not self.prefix
            or any(type(move) is not Move for move in self.prefix)
            or any(
                move.run_id != self.run.id or move.sequence != ordinal
                for ordinal, move in enumerate(self.prefix, 1)
            )
            or any(move.state is not MoveState.COMPLETED for move in self.prefix[:-1])
            or self.prefix[-1].state is not MoveState.RUNNING
            or self.prefix[-1].move_type != AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
            or any(
                type(value) is not str or not value
                for value in (self.actor_id, self.intent_id, self.started_id)
            )
        ):
            raise ValueError("function_tool_model_settlement_facts_invalid")
        terminal = parse_model_invocation_terminal_payload(self.terminal_payload)
        trace = parse_capability_invocation_trace_payload(self.trace_payload)
        if (
            terminal["terminal_state"] != "completed"
            or trace["invocation_state"] != "succeeded"
            or terminal["caller_plugin_id"] != self.actor_id
            or trace["caller_plugin_id"] != self.actor_id
            or terminal["capability_name"] != "model.infer"
            or trace["capability_name"] != "model.infer"
            or any(
                terminal[key] != trace[key]
                for key in ("invocation_id", "selected_provider_id", "selected_provider_plugin_id")
            )
        ):
            raise ValueError("function_tool_model_settlement_payload_mismatch")

    def detached_for_apply(self):
        result = object.__new__(type(self))
        for field in fields(self):
            object.__setattr__(result, field.name, _copy_start_value(getattr(self, field.name)))
        result._validate()
        return result

    @property
    def job_id(self):
        return self.job.id

    @property
    def run_id(self):
        return self.run.id

    @property
    def delegation_id(self):
        return self.prefix[-1].payload["delegation_id"]

    @property
    def prefix_read_limit(self):
        return len(self.prefix) + 1


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolModelSettlementResult:
    """Provisional records; the outer writer retains receipt and cleanup duties."""

    command: FunctionToolModelSettlementCommand
    move: Move
    terminal: Event
    trace: Event
    relation: Relation


class FunctionToolModelSettlementWriter(Protocol):
    def apply_function_tool_model_settlement(
        self,
        command: FunctionToolModelSettlementCommand,
        *,
        scope: TransactionScope,
    ) -> FunctionToolModelSettlementResult | None:
        """Apply the exact command, or decline before reads/writes for scalar fallback."""
        ...
