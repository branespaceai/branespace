"""A conditional, callback-free start of one model Move in a captured Run."""

from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from json import loads
from typing import Any

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationScope,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialModelInferenceIntent,
    AgentRunSequentialModelInputSelection,
    AgentRunSequentialMoveMetadata,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicy,
    AgentRunPolicySnapshot,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    parse_model_invocation_started_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStoreIdentity,
)

# Schema validation needs these generated coordinates before the native command
# has allocated them. These values are never persisted or accepted as receipts.
_SCHEMA_MOVE = "00000000-0000-4000-8000-000000000001"
_SCHEMA_SELECTION = "00000000-0000-4000-8000-000000000002"


def _detached_json(value):
    # Normalize the host's schema-validated event fields and decoded records.
    # The fixed apply boundary accepts only the resulting owned JSON graph.
    return loads(canonical_json_bytes(value))


def _require_inert_json(value):
    if type(value) is dict:
        for key, item in dict.items(value):
            if type(key) is not str:
                raise ValueError("Model start command contains a noncanonical key.")
            _require_inert_json(item)
    elif type(value) is list:
        for item in list.__iter__(value):
            _require_inert_json(item)
    elif value is not None and type(value) not in (str, int, float, bool):
        raise ValueError("Model start command contains a caller-owned value.")


_MODEL_FACTS = (
    Job,
    Run,
    Move,
    SequentialRunDelegation,
    SequentialRunDelegationScope,
    AgentRunPolicy,
    AgentRunPolicySnapshot,
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStoreIdentity,
)
_MODEL_STATES = (
    JobState,
    RunState,
    MoveState,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)


def _copy_start_value(value, *, constructing=False):
    if type(value) in _MODEL_FACTS:
        result = object.__new__(type(value))
        for field in fields(value):
            object.__setattr__(
                result,
                field.name,
                _copy_start_value(getattr(value, field.name), constructing=constructing),
            )
        return result
    if type(value) in _MODEL_STATES:
        return value
    if type(value) is tuple:
        return tuple(_copy_start_value(item, constructing=constructing) for item in value)
    if constructing:
        # Domain record constructors freeze JSON into wrappers. Materialize
        # those in host construction; fixed apply accepts only exact inert data.
        return _detached_json(value)
    if type(value) is dict:
        result = {}
        for key, item in dict.items(value):
            if type(key) is not str:
                raise ValueError("Model start command contains a caller-owned key.")
            result[key] = _copy_start_value(item)
        return result
    if type(value) is list:
        return [_copy_start_value(item) for item in list.__iter__(value)]
    if value is None or type(value) in (str, int, float, bool):
        return value
    raise ValueError("Model start command contains a caller-owned value.")


def _require_scalars(record, *, strings=(), integers=(), optional_strings=()):
    if (
        any(type(getattr(record, name)) is not str for name in strings)
        or any(type(getattr(record, name)) is not int for name in integers)
        or any(
            getattr(record, name) is not None and type(getattr(record, name)) is not str
            for name in optional_strings
        )
    ):
        raise ValueError("Model start command contains a caller-owned scalar.")


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolModelStartFacts:
    """Raw claim facts from the original writer, with no permission decision."""

    history: CoreHistoryAdmission
    job: Job | None
    run: Run | None
    delegation: SequentialRunDelegation | None
    prefix: tuple[Move, ...]
    captured_policy: AgentRunPolicySnapshot
    current_policy: AgentRunPolicySnapshot


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolModelStartCommand:
    """Exact writer-owned facts and event fields for one atomic start.

    Current admission and this command use the same serialized transaction.
    The adapter compares the exact parents, delegation, whole prefix and both
    policies, then creates/starts one Move and appends its selection, intent and
    child started event. Fixed application executes no supplied callable; exact
    results become usable only after acknowledged commit and confirmed cleanup.
    """

    history: CoreHistoryAdmission
    job: Job
    run: Run
    delegation: SequentialRunDelegation
    prefix: tuple[Move, ...]
    captured_policy: AgentRunPolicySnapshot
    current_policy: AgentRunPolicySnapshot
    model_round_ordinal: int
    actor_id: str
    move_metadata: Mapping[str, Any]
    selection_fields: Mapping[str, Any]
    intent_fields: Mapping[str, Any]
    started_fields: Mapping[str, Any]

    def __post_init__(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.job) is not Job
            or self.job.state is not JobState.RUNNING
            or type(self.run) is not Run
            or self.run.state is not RunState.RUNNING
            or self.run.job_id != self.job.id
            or type(self.delegation) is not SequentialRunDelegation
            or (self.delegation.scope.job_id, self.delegation.scope.run_id)
            != (self.job.id, self.run.id)
            or type(self.prefix) is not tuple
            or any(type(move) is not Move for move in self.prefix)
            or len({move.id for move in self.prefix}) != len(self.prefix)
            or any(
                (move.run_id, move.sequence, move.state)
                != (self.run.id, ordinal, MoveState.COMPLETED)
                for ordinal, move in enumerate(self.prefix, 1)
            )
            or type(self.captured_policy) is not AgentRunPolicySnapshot
            or type(self.current_policy) is not AgentRunPolicySnapshot
            or type(self.model_round_ordinal) is not int
            or self.model_round_ordinal
            != 1
            + sum(
                move.move_type == AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
                for move in self.prefix
            )
            or type(self.actor_id) is not str
            or not self.actor_id
        ):
            raise ValueError("function_tool_model_start_command_invalid")
        self._require_record_scalars()
        object.__setattr__(self, "job", replace(self.job, payload=_detached_json(self.job.payload)))
        object.__setattr__(self, "run", replace(self.run))
        object.__setattr__(
            self,
            "prefix",
            tuple(replace(move, payload=_detached_json(move.payload)) for move in self.prefix),
        )
        object.__setattr__(
            self,
            "delegation",
            replace(
                self.delegation,
                scope=SequentialRunDelegationScope(
                    _detached_json(self.delegation.scope.payload),
                ),
            ),
        )
        for name in ("captured_policy", "current_policy"):
            value = getattr(self, name)
            object.__setattr__(self, name, replace(value, policy=replace(value.policy)))
        self.captured_policy.policy.require_permits(model_round_ordinal=self.model_round_ordinal)
        self.current_policy.policy.require_permits(model_round_ordinal=self.model_round_ordinal)
        for name in ("move_metadata", "selection_fields", "intent_fields", "started_fields"):
            object.__setattr__(self, name, _detached_json(getattr(self, name)))
        metadata = AgentRunSequentialMoveMetadata(self.move_metadata).payload
        if (
            "move_id" in self.selection_fields
            or "move_id" in self.intent_fields
            or "model_input_selection_event_id" in self.intent_fields
            or metadata["delegation_id"] != self.delegation.delegation_id
            or metadata["delegation_revision_at_admission"] != self.delegation.revision
            or metadata["delegation_scope_digest"] != self.delegation.delegation_scope_digest
            or any(
                value["agent_provider_plugin_id"] != self.actor_id
                or value["binding_digest"] != metadata["binding_digest"]
                for value in (self.selection_fields, self.intent_fields)
            )
            or any(
                (value["job_id"], value["run_id"]) != (self.job.id, self.run.id)
                for value in (self.selection_fields, self.intent_fields)
            )
        ):
            raise ValueError("function_tool_model_start_payload_mismatch")
        self.selection_payload(_SCHEMA_MOVE)
        self.intent_payload(_SCHEMA_MOVE, _SCHEMA_SELECTION)
        self.started_payload()
        # Preserve exact record-scalar rejection before normalizing JSON backing.
        self._require_record_scalars()
        for field in fields(self):
            object.__setattr__(
                self, field.name, _copy_start_value(getattr(self, field.name), constructing=True)
            )
        self.require_inert_data()

    def detached_for_apply(self):
        """Copy each exact inert node once; never traverse substituted wrappers."""
        result = object.__new__(type(self))
        for field in fields(self):
            object.__setattr__(result, field.name, _copy_start_value(getattr(self, field.name)))
        result.require_inert_data()
        return result

    def require_inert_data(self):
        self._require_record_scalars()
        for value in (
            self.job.payload,
            self.delegation.scope.payload,
            *(move.payload for move in self.prefix),
            self.move_metadata,
            self.selection_fields,
            self.intent_fields,
            self.started_fields,
        ):
            _require_inert_json(value)

    def _require_record_scalars(self):
        """Reject supplied containers without rematerializing them under a writer."""
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.job) is not Job
            or type(self.run) is not Run
            or type(self.delegation) is not SequentialRunDelegation
            or type(self.delegation.scope) is not SequentialRunDelegationScope
            or type(self.prefix) is not tuple
            or any(type(move) is not Move for move in self.prefix)
            or type(self.captured_policy) is not AgentRunPolicySnapshot
            or type(self.current_policy) is not AgentRunPolicySnapshot
        ):
            raise ValueError("Model start command contains foreign facts.")
        _require_scalars(self, strings=("actor_id",), integers=("model_round_ordinal",))
        _require_scalars(self.job, strings=("id", "job_type", "created_at", "updated_at"))
        _require_scalars(self.run, strings=("id", "job_id", "created_at", "updated_at"))
        if type(self.job.state) is not JobState or type(self.run.state) is not RunState:
            raise ValueError("Model start command contains foreign parent states.")
        for move in self.prefix:
            _require_scalars(
                move,
                strings=("id", "run_id", "move_type", "created_at", "updated_at"),
                integers=("sequence",),
            )
            if type(move.state) is not MoveState:
                raise ValueError("Model start command contains a foreign Move state.")
        _require_scalars(
            self.delegation,
            strings=("delegation_scope_digest", "state_changed_at", "schema_id"),
            integers=("revision", "allowance_reserved", "next_allowance_ordinal", "schema_version"),
            optional_strings=("active_operation_id", "terminal_at"),
        )
        if (
            type(self.delegation.state) is not SequentialRunDelegationState
            or self.delegation.terminal_reason is not None
            and type(self.delegation.terminal_reason) is not SequentialRunDelegationTerminalReason
        ):
            raise ValueError("Model start command contains a foreign delegation state.")
        for policy in (self.captured_policy, self.current_policy):
            if (
                policy.revision is not None
                and type(policy.revision) is not int
                or type(policy.policy) is not AgentRunPolicy
                or type(policy.policy.maximum_model_rounds) is not int
            ):
                raise ValueError("Model start command contains a foreign policy value.")

    @property
    def job_id(self):
        return self.job.id

    @property
    def run_id(self):
        return self.run.id

    @property
    def delegation_id(self):
        return self.delegation.delegation_id

    @property
    def prefix_read_limit(self):
        return len(self.prefix) + 1

    def selection_payload(self, move_id):
        return AgentRunSequentialModelInputSelection(
            {
                **self.selection_fields,
                "move_id": move_id,
            }
        ).payload

    def intent_payload(self, move_id, selection_event_id):
        return AgentRunSequentialModelInferenceIntent(
            {
                **self.intent_fields,
                "move_id": move_id,
                "model_input_selection_event_id": selection_event_id,
            }
        ).payload

    def started_payload(self):
        payload = parse_model_invocation_started_payload(self.started_fields)
        if (
            payload["caller_plugin_id"] != self.actor_id
            or payload["capability_name"] != "model.infer"
            or any(
                payload[started] != self.intent_fields[intent]
                for started, intent in (
                    ("invocation_id", "child_model_invocation_id"),
                    ("selected_provider_id", "model_provider_id"),
                    ("selected_provider_plugin_id", "model_provider_plugin_id"),
                    ("selected_model_id", "model_id"),
                    ("request_schema_id", "request_schema_id"),
                    ("response_schema_id", "response_schema_id"),
                    ("authority_scope_schema_id", "model_authority_scope_schema_id"),
                    ("authority_scope_digest", "model_authority_scope_digest"),
                )
            )
        ):
            raise ValueError("function_tool_model_start_child_mismatch")
        return payload


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolModelStartResult:
    """Provisional until owner commit/cleanup; exact facts then need no reread."""

    command: FunctionToolModelStartCommand
    move: Move
    selection: Event
    intent: Event
    started: Event

    def require_exact_result(self):
        command = self.command
        if (
            type(command) is not FunctionToolModelStartCommand
            or type(self.move) is not Move
            or (self.move.run_id, self.move.move_type, self.move.sequence, self.move.state)
            != (
                command.run_id,
                AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
                len(command.prefix) + 1,
                MoveState.RUNNING,
            )
            or self.move.payload != command.move_metadata
            or any(
                type(event) is not Event for event in (self.selection, self.intent, self.started)
            )
            or not self.selection.sequence < self.intent.sequence < self.started.sequence
            or len({self.selection.id, self.intent.id, self.started.id}) != 3
        ):
            raise ValueError("function_tool_model_start_result_invalid")
        for event, kind, source, payload in (
            (
                self.selection,
                SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
                AGENT_RUN_EVENT_SOURCE,
                command.selection_payload(self.move.id),
            ),
            (
                self.intent,
                AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                AGENT_RUN_EVENT_SOURCE,
                command.intent_payload(self.move.id, self.selection.id),
            ),
            (
                self.started,
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_EVENT_SOURCE,
                command.started_payload(),
            ),
        ):
            if (
                event.event_type != kind
                or event.source != source
                or event.actor_id != command.actor_id
                or event.payload != payload
            ):
                raise ValueError("function_tool_model_start_result_invalid")
