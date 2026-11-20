"""One live function-tool result through the shared flow to a canonical turn.

The source cannot be reconstructed from a saved response. Each instance adopts
one still-unclaimed launch, and its sink publishes at most once under the
ordinary conversation generation/revision fence.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from threading import current_thread

from branespace.app.services.agents.runs.function_tools.construction.preparation import (
    seal_function_tool_construction,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run_in_storage,
)
from branespace.app.services.agents.runs.function_tools.preparation.launch_custody import (
    FunctionToolInitialLaunchCustody,
)
from branespace.app.services.agents.runs.sequential.construction.operation.operators import (
    _seal_response_construction_operators,
)
from branespace.app.services.agents.runs.sequential.construction.operation.source import (
    _SequentialPublicTextSubjectCodec,
)
from branespace.app.services.agents.runs.sequential.inspection.snapshot import (
    _observation,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _require_current_claim,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.lifecycle.sequential_completion import (
    require_function_tool_completion_record,
)
from branespace.app.services.agents.sessions.personal.sequential_completion import (
    sequential_turn_session,
)
from branespace.app.services.agents.tools.preparation.storage import (
    runtime_storage_provider,
)
from branespace.app.services.construction_flows.claims import _ConstructionFlowClaimRegistry
from branespace.app.services.construction_flows.contracts import (
    _BoundConstructionGate,
    _BoundConstructionSink,
    _BoundConstructionSource,
    _CapturedConstructionCandidate,
    _ConstructionHostAuthority,
    _ConstructionSinkResult,
    _ConstructionSubjectSnapshot,
)
from branespace.app.services.construction_flows.coordinator import _prepare_construction_flow
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    agent_run_sequential_response_construction_authority_binding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionExecutionId,
    ConstructionGateVerdict,
    ConstructionSinkState,
    Sha256Digest,
)
from branespace.kernel.domain.extensions.runtime import Job, Run
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.tools.agent.authority.response_construction import (
    CONSTRUCTION_DISCLOSURE,
)
from branespace.kernel.ports.extensions.runtime import read_job_and_run

_GUARD = object()
_UNAVAILABLE = "function_tool_response_construction_unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _ObservationFacts:
    job: Job
    run: Run
    observation_claim_events: tuple[Event, ...]
    observation_terminal_events: tuple[Event, ...]
    observation_memory_events: tuple[Event, ...]


def _read_observation(storage, turn):
    """Read bounded facts through the same selected snapshot as consent and Run proof."""
    job, run = read_job_and_run(storage.runtime, turn.job_id, turn.run_id)
    if (
        job is None
        or run is None
        or run.job_id != job.id
        or job.payload.get("invocation_id") != turn.agent_run_invocation_id
    ):
        raise ValueError(_UNAVAILABLE)

    def events(kind):
        return storage.events.list_events_by_type(
            event_types=(kind,), invocation_id=turn.agent_run_invocation_id, limit=2
        )

    claims = events(SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE)
    terminals = events(SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE)
    references = {
        event_id
        for terminal in terminals
        for event_id in (
            terminal.payload.get("memory_intent_event_id"),
            terminal.payload.get("memory_outcome_event_id"),
        )
        if type(event_id) is str
    }
    memory = tuple(
        sorted(
            (event for ref in references if (event := storage.events.get_event(ref)) is not None),
            key=lambda event: event.sequence,
        )
    )
    return _ObservationFacts(job, run, claims, terminals, memory)


class _PrivateConstructionCustody:
    def __repr__(self):
        return "<private function-tool response construction custody>"

    def __copy__(self):
        raise TypeError(_UNAVAILABLE)

    def __deepcopy__(self, memo):
        raise TypeError(_UNAVAILABLE)

    def __reduce_ex__(self, protocol):
        raise TypeError(_UNAVAILABLE)


class ConstructedFunctionToolOutput(_PrivateConstructionCustody):
    """Only the admitted sink may hand this one-use output to publication."""

    def __init__(self, *, guard, owner, blocks):
        if guard is not _GUARD or not owner.sink_opened:
            raise ValueError(_UNAVAILABLE)
        self._owner = owner
        self._turn = owner.turn
        self._response = sha256(canonical_json_bytes(owner.response.payload)).digest()
        self._blocks = freeze_json_like(blocks)
        self._provenance = freeze_json_like(
            {
                "schema_id": CONSTRUCTION_DISCLOSURE,
                "schema_version": 1,
                "turn_id": owner.turn.turn_id,
                "conversation_id": owner.turn.conversation_id,
                "agent_run_invocation_id": owner.turn.agent_run_invocation_id,
                "job_id": owner.turn.job_id,
                "run_id": owner.turn.run_id,
                "initial_challenge_id": owner.challenge.challenge_id,
                "initial_plan_commitment": owner.challenge.payload["plan_commitment"],
                "construction_display": owner.prepared.construction.display,
            }
        )

    def claim(self, *, response, turn, context):
        if (
            self._blocks is None
            or turn != self._turn
            or (sha256(canonical_json_bytes(response.payload)).digest() != self._response)
        ):
            raise ValueError(_UNAVAILABLE)
        try:
            # The writer rechecks the same authority and facts before publishing.
            # No operator is invoked or candidate reconstructed in this transaction.
            self._owner.require_current_in_session(context)
        except Exception:
            raise ValueError(_UNAVAILABLE) from None
        blocks, provenance = self._blocks, self._provenance
        self._blocks = self._provenance = self._response = self._turn = self._owner = None
        return blocks, provenance


class FunctionToolTurnConstruction(_PrivateConstructionCustody):
    def __init__(self, custody):
        if type(custody) is not FunctionToolInitialLaunchCustody or (
            current_thread() is not custody._thread
            or custody._claimed
            or custody._closed
            or custody._prepared.construction is None
            or custody._turn is None
        ):
            raise ValueError(_UNAVAILABLE)
        self.prepared, self.turn = custody._prepared, custody._turn
        self.provider = runtime_storage_provider(
            self.prepared.profile.home, self.prepared.profile.agent.generation
        )
        self.history = self.prepared.computer._storage_history
        self.challenge = custody._token.challenge
        self.custody = custody
        self.thread = current_thread()
        self.started = self.captured = self.sink_opened = False
        self.response = self.terminal = self.service = self.artifacts = None
        self.observation = None
        self.codec = _SequentialPublicTextSubjectCodec()
        self.plan = seal_function_tool_construction(
            prepared=self.prepared.construction,
            authority_scope=self.prepared.authority,
            invocation_id=self.turn.agent_run_invocation_id,
        )

    def current(self, plan):
        try:
            if plan is not self.plan or current_thread() is not self.thread:
                raise ValueError
            with sequential_turn_session(
                self.provider, claimed=self.turn, expected_history=self.history, readonly=True
            ) as context:
                self.require_current_in_session(context)
            return ConstructionAdmissionReason.CURRENT
        except Exception:
            return ConstructionAdmissionReason.UNAVAILABLE

    def require_current_in_session(self, context):
        if (
            current_thread() is not self.thread
            or not self.started
            or self.response is None
            or self.observation is None
        ):
            raise ValueError(_UNAVAILABLE)
        self.prepared.construction.require_current()
        storage = context.session
        storage.history.require_current(self.history)
        selected = tuple(
            ("plugin_runtime", stage["provider_plugin_id"])
            for stage in self.prepared.construction.display["stages"]
        )
        if selected:
            publication = self.prepared.profile.agent.generation._publication_metadata
            if storage.preparation_changes.read(
                cursor=publication.cursor, runtime_only=True, scope=context.scope
            ).affects(selected):
                raise ValueError(_UNAVAILABLE)
        principal = require_personal_scope(storage)
        if storage.conversations.get_private_session(self.turn.conversation_id, principal) is None:
            raise ValueError(_UNAVAILABLE)
        _require_current_claim(
            context.turns.get(self.turn.turn_id),
            claimed=self.turn,
            generation_id=self.turn.claimed_generation_id,
        )
        persisted = storage.sequential_challenges.get(self.challenge.challenge_id)
        if (
            persisted != self.challenge
            or persisted.state.value != "consumed"
            or persisted.payload["plan_commitment"] != self.prepared.prepare_result.plan_commitment
            or self.prepared.prepare_result.plan.payload["response_construction"]
            != self.prepared.construction.display
        ):
            raise ValueError(_UNAVAILABLE)
        require_function_tool_completion_record(
            inspect_function_tool_run_in_storage(
                storage,
                home=self.prepared.profile.home,
                job_id=self.turn.job_id,
                expected_history=self.history,
            ),
            payload=self.response.payload,
            invocation_id=self.turn.agent_run_invocation_id,
            profile=self.turn.execution_profile,
            turn_id=self.turn.turn_id,
        )
        rows = _read_observation(storage, self.turn)
        lane, _ = _observation(rows, metadata=rows.job.payload)
        if lane != self.observation.observation_lane_state or (
            tuple(event.id for event in rows.observation_claim_events)
            != (
                ()
                if self.observation.claim_event_id is None
                else (self.observation.claim_event_id,)
            )
            or tuple(event.id for event in rows.observation_terminal_events)
            != (
                ()
                if self.observation.terminal_event_id is None
                else (self.observation.terminal_event_id,)
            )
        ):
            raise ValueError(_UNAVAILABLE)

    def revalidate(self, check):
        if check.stage not in self.plan.stages:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        return self.current(check.plan)

    def publish(self, *, execution, service, artifacts):
        if self.started or current_thread() is not self.thread or not self.custody._closed:
            raise ValueError(_UNAVAILABLE)
        self.started = True
        if (
            execution.state != "succeeded"
            or execution.response is None
            or (
                execution.observation is None
                or execution.observation.agent_terminal_state != "completed"
                or execution.observation.observation_lane_state
                not in {"disabled", "succeeded", "failed", "outcome_unknown"}
            )
        ):
            raise ValueError(_UNAVAILABLE)
        self.response = AgentRunSequentialResponse(execution.response)
        self.observation = execution.observation
        self.service, self.artifacts = service, artifacts
        try:
            authority = _ConstructionHostAuthority(
                initiator=self.plan.initiator,
                binding=agent_run_sequential_response_construction_authority_binding(
                    self.prepared.authority
                ),
                revalidator=self,
            )
            source, gate, sink = _Source(self), _Gate(self), _Sink(self)
            flow = _prepare_construction_flow(
                plan=self.plan,
                execution_id=ConstructionExecutionId(self.turn.agent_run_invocation_id),
                source=_BoundConstructionSource(self.plan.source, source),
                gate=_BoundConstructionGate(self.plan.gate, gate),
                sink=_BoundConstructionSink(self.plan.sink, sink),
                codec=self.codec,
                operators=_seal_response_construction_operators(
                    plan=self.plan,
                    preflight=self.prepared.construction.preflight,
                    codec=self.codec,
                    authority=authority,
                ),
                claims=_ConstructionFlowClaimRegistry(),
                runtime_fence=self.prepared.construction.preflight._runtime_fence,
            )
            flow.evaluate()
            return self.terminal
        except Exception:
            # The caller preserves sink uncertainty separately from a withheld response.
            return None
        finally:
            self.response = self.service = self.artifacts = self.observation = None


class _Adapter:
    def __init__(self, owner, binding):
        self.owner, self.binding = owner, binding

    def revalidate(self, plan):
        return self.owner.current(plan)


class _Source(_Adapter):
    def __init__(self, owner):
        super().__init__(owner, owner.plan.source)

    def capture(self):
        owner = self.owner
        if owner.captured or owner.current(owner.plan) is not ConstructionAdmissionReason.CURRENT:
            raise ValueError(_UNAVAILABLE)
        owner.captured = True
        snapshot = owner.codec.decode_response(
            {
                "schema_version": 1,
                "blocks": owner.response.payload["output"],
            }
        )
        return _CapturedConstructionCandidate(
            source_binding_commitment=owner.plan.source_binding_commitment,
            source_result_commitment=Sha256Digest(
                "sha256:" + sha256(canonical_json_bytes(owner.response.payload)).hexdigest()
            ),
            snapshot=snapshot,
        )


class _Gate(_Adapter):
    def __init__(self, owner):
        super().__init__(owner, owner.plan.gate)

    def evaluate(self, snapshot: _ConstructionSubjectSnapshot):
        self.owner.codec.validate_snapshot(snapshot)
        message_content_bytes_from_text_blocks(
            tuple(block["text"] for block in json.loads(snapshot.payload)["blocks"])
        )
        if self.owner.current(self.owner.plan) is not ConstructionAdmissionReason.CURRENT:
            raise ValueError(_UNAVAILABLE)
        return ConstructionGateVerdict.ALLOW


class _Sink(_Adapter):
    def __init__(self, owner):
        super().__init__(owner, owner.plan.sink)

    def claim_and_consume(self, *, plan, action, snapshot):
        owner = self.owner
        if (
            owner.sink_opened
            or owner.current(plan) is not ConstructionAdmissionReason.CURRENT
            or (
                action.plan_commitment != plan.plan_commitment
                or action.sink_binding_commitment != plan.sink_binding_commitment
            )
        ):
            raise ValueError(_UNAVAILABLE)
        owner.codec.validate_snapshot(snapshot)
        owner.sink_opened = True
        output = ConstructedFunctionToolOutput(
            guard=_GUARD,
            owner=owner,
            blocks=json.loads(snapshot.payload)["blocks"],
        )
        owner.terminal = owner.service.complete_sequential_turn(
            claimed=owner.turn,
            generation_id=owner.turn.claimed_generation_id,
            response_payload=owner.response.payload,
            agent_run_invocation_id=owner.turn.agent_run_invocation_id,
            artifacts=owner.artifacts,
            _constructed_output=output,
            expected_history=owner.prepared.computer._storage_history,
        )
        return _ConstructionSinkResult(ConstructionSinkState.SUCCEEDED)
