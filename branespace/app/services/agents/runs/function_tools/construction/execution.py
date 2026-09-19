"""One live function-tool result through the shared flow to a canonical turn.

The source cannot be reconstructed from a saved response. Each instance adopts
one still-unclaimed launch, and its sink publishes at most once under the
ordinary conversation generation/revision fence.
"""

from __future__ import annotations

import json
from hashlib import sha256
from threading import current_thread

from branespace.app.services.agents.runs.function_tools.construction.preparation import (
    seal_function_tool_construction,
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
from branespace.app.services.agents.runs.sequential.inspection.sqlite import (
    SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
    _observation,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.sessions.lifecycle.sequential_completion import (
    require_proven_sequential_completion,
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
from branespace.data_layer.sqlite.agents.delegations.function_tool_inspection import (
    read_function_tool_observation,
)
from branespace.data_layer.sqlite.database.manager import database_path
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
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.tools.agent.authority.response_construction import (
    CONSTRUCTION_DISCLOSURE,
)

_GUARD = object()
_UNAVAILABLE = "function_tool_response_construction_unavailable"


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

    def claim(self, *, response, turn):
        if (
            self._blocks is None
            or turn != self._turn
            or (sha256(canonical_json_bytes(response.payload)).digest() != self._response)
        ):
            raise ValueError(_UNAVAILABLE)
        blocks, provenance = self._blocks, self._provenance
        self._blocks = self._provenance = self._response = self._turn = None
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
            self.prepared.construction.require_current()
            persisted = read_durable_sequential_run_challenge(
                app_home=self.prepared.profile.home,
                challenge_id=self.challenge.challenge_id,
            )
            if (
                persisted != self.challenge
                or persisted.state.value != "consumed"
                or (
                    persisted.payload["plan_commitment"]
                    != self.prepared.prepare_result.plan_commitment
                    or self.prepared.prepare_result.plan.payload["response_construction"]
                    != self.prepared.construction.display
                )
            ):
                raise ValueError
            if self.response is not None:
                require_proven_sequential_completion(
                    app_home=self.prepared.profile.home,
                    response=self.response,
                    invocation_id=self.turn.agent_run_invocation_id,
                    execution_profile=self.turn.execution_profile,
                    bound_turn_id=self.turn.turn_id,
                )
                rows = read_function_tool_observation(
                    database_path=database_path(self.prepared.profile.home),
                    job_id=self.turn.job_id,
                    run_id=self.turn.run_id,
                    invocation_id=self.turn.agent_run_invocation_id,
                    vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
                )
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
                    raise ValueError
            return ConstructionAdmissionReason.CURRENT
        except Exception:
            return ConstructionAdmissionReason.UNAVAILABLE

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
        )
        return _ConstructionSinkResult(ConstructionSinkState.SUCCEEDED)
