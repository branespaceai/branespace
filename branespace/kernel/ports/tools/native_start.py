"""Fixed Web/Image Move intent data; authority remains with the original writer."""

from dataclasses import dataclass, fields
from typing import Any

from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialMoveMetadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    sequential_native_tool_intent_payload,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

from .model_start import _SCHEMA_MOVE, _copy_start_value

_MOVE_TYPES = {
    "web_search": AGENT_RUN_SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    "image_generation": AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
}


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolNativeStartCommand:
    """Exact original parents/prefix and inert fields for three canonical events.

    The host captures inert inputs before entering the writer. Admission binds
    the exact delegation revision inside it; the prepared command grants no authority.
    """

    history: CoreHistoryAdmission
    job: Job
    run: Run
    prefix: tuple[Move, ...]
    actor_id: str
    move_metadata: dict[str, Any]
    intent_fields: dict[str, Any]

    def __post_init__(self):
        self._validate()
        for field in fields(self):
            object.__setattr__(
                self, field.name, _copy_start_value(getattr(self, field.name), constructing=True)
            )

    def _validate(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.job) is not Job
            or type(self.run) is not Run
            or type(self.prefix) is not tuple
            or any(type(move) is not Move for move in self.prefix)
            or type(self.actor_id) is not str
            or not self.actor_id
            or self.job.state is not JobState.RUNNING
            or self.run.state is not RunState.RUNNING
            or self.run.job_id != self.job.id
            or any(
                move.run_id != self.run.id
                or move.sequence != ordinal
                or move.state is not MoveState.COMPLETED
                for ordinal, move in enumerate(self.prefix, 1)
            )
        ):
            raise ValueError("function_tool_native_start_facts_invalid")
        metadata = AgentRunSequentialMoveMetadata(self.move_metadata).payload
        if metadata["move_role"] not in _MOVE_TYPES:
            raise ValueError("function_tool_native_start_role_invalid")
        intent = self.intent_payload(_SCHEMA_MOVE)
        if (
            (intent["job_id"], intent["run_id"]) != (self.job.id, self.run.id)
            or intent["agent_provider_plugin_id"] != self.actor_id
            or any(
                intent[key] != metadata[key]
                for key in (
                    "move_role",
                    "binding_digest",
                    "role_binding_digest",
                    "execution_profile",
                    "invocation_id",
                    "agent_provider_id",
                    "agent_provider_plugin_id",
                )
            )
        ):
            raise ValueError("function_tool_native_start_payload_mismatch")

    def detached_for_apply(self):
        """Validate and copy exact inert nodes in one pass under native custody."""
        result = object.__new__(type(self))
        for field in fields(self):
            object.__setattr__(result, field.name, _copy_start_value(getattr(self, field.name)))
        # Pure schema validation runs only on the newly owned exact graph. It
        # rejects post-construction edits, including bool/numeric aliases.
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
        return self.move_metadata["delegation_id"]

    @property
    def prefix_read_limit(self):
        return len(self.prefix) + 1

    @property
    def move_type(self):
        return _MOVE_TYPES[self.move_metadata["move_role"]]

    def intent_payload(self, move_id):
        return sequential_native_tool_intent_payload({**self.intent_fields, "move_id": move_id})


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolNativeStartResult:
    """Provisional until owner commit/cleanup and independent intent readback."""

    command: FunctionToolNativeStartCommand
    move: Move
    intent: Event
