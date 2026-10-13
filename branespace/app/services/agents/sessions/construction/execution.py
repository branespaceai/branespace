"""One live ordinary Agent response through LOS before conversation publication.

The prepared source is process-local, one-use custody. Durable review and Run
facts prove currentness; neither can recreate a candidate or replay operators.
"""

from __future__ import annotations

import json
from hashlib import sha256
from threading import Lock, current_thread

from branespace.app.services.agents.runs.core.profile_inspection import inspect_agent_run_by_profile
from branespace.app.services.agents.runs.sequential.construction.operation.operators import (
    _seal_response_construction_operators,
)
from branespace.app.services.agents.runs.sequential.construction.operation.source import (
    _SequentialPublicTextSubjectCodec,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.sessions.construction.preparation import (
    seal_conversation_construction,
)
from branespace.app.services.agents.sessions.context.turn_context import turn_binding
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
)
from branespace.app.services.construction_flows.coordinator import _prepare_construction_flow
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
    validate_sequential_run_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sessions.response_construction import CONSTRUCTION_DISCLOSURE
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

_GUARD = object()
_UNAVAILABLE = "conversation_response_construction_unavailable"


class _PrivateCustody:
    def __repr__(self):
        return "<private conversation construction custody>"

    def __copy__(self):
        raise TypeError(_UNAVAILABLE)

    def __deepcopy__(self, memo):
        raise TypeError(_UNAVAILABLE)

    def __reduce_ex__(self, protocol):
        raise TypeError(_UNAVAILABLE)


class ConstructedConversationOutput(_PrivateCustody):
    """A single destination-bound handoff, including across worker threads."""

    def __init__(self, *, guard, owner, blocks):
        if guard is not _GUARD or not owner.sink_opened:
            raise ValueError(_UNAVAILABLE)
        self._lock = Lock()
        self._owner = owner
        self._response_digest = sha256(canonical_json_bytes(owner.response.payload)).digest()
        self._blocks = freeze_json_like(blocks)
        self._provenance = freeze_json_like(
            {
                "schema_id": CONSTRUCTION_DISCLOSURE,
                "schema_version": 1,
                "turn_id": owner.turn.turn_id,
                "conversation_id": owner.turn.conversation_id,
                "agent_run_invocation_id": owner.invocation_id,
                "job_id": owner.response.payload["job_id"],
                "run_id": owner.response.payload["run_id"],
                "review_challenge_id": owner.review["challenge_id"],
                "review_plan_commitment": owner.review["plan_commitment"],
                "initial_challenge_id": owner.prepare_result.challenge_packet.challenge_id,
                "initial_plan_commitment": owner.prepare_result.plan_commitment,
                "construction_display": owner.prepared.display,
            }
        )

    def claim(self, *, response, turn):
        with self._lock:
            owner = self._owner
            if (
                owner is None
                or turn != owner.turn
                or (
                    sha256(canonical_json_bytes(response.payload)).digest() != self._response_digest
                )
            ):
                raise ValueError(_UNAVAILABLE)
            # Consume even on a failed fresh fence; publication is never retried.
            self._owner = None
            try:
                owner.require_current()
                return self._blocks, self._provenance
            finally:
                owner.response = None
                self._blocks = self._provenance = self._response_digest = None
                owner.reviews.finish(turn_id=owner.turn.turn_id)

    def discard(self):
        with self._lock:
            owner, self._owner = self._owner, None
            self._blocks = self._provenance = self._response_digest = None
            if owner is not None:
                owner.response = None
                owner.reviews.finish(turn_id=owner.turn.turn_id)


class ConversationTurnConstruction(_PrivateCustody):
    def __init__(
        self,
        *,
        home,
        claimed,
        prepared,
        review,
        reviews,
        prepare_result,
        storage_provider,
        expected_history,
    ):
        if storage_provider is None:
            raise TypeError("conversation construction requires selected storage.")
        self._storage_provider = storage_provider
        self._expected_history = expected_history
        plan = review.plan
        request = prepare_result.challenge_packet.prepare_request.payload["request"]
        if (
            plan["turn_id"] != claimed.turn_id
            or plan["conversation_id"] != claimed.conversation_id
            or plan["run_plan_commitment"] != prepare_result.plan_commitment
            or request["metadata"].get("branespace.conversation_turn.v1") != turn_binding(claimed)
        ):
            raise ValueError(_UNAVAILABLE)
        challenge = read_durable_sequential_run_challenge(
            app_home=home,
            challenge_id=prepare_result.challenge_packet.challenge_id,
            storage_provider=self._storage_provider,
            expected_history=self._expected_history,
        )
        if challenge is None:
            raise ValueError(_UNAVAILABLE)
        validate_sequential_run_challenge_prepare_result(challenge, prepare_result=prepare_result)
        self.home, self.turn = home, claimed
        self.prepared, self.approval, self.reviews = prepared, review, reviews
        self.review = review.plan
        self.prepare_result = prepare_result
        self.invocation_id = prepare_result.plan.payload["invocation_id"]
        self.thread = current_thread()
        self.started = self.captured = self.sink_opened = False
        self.response = self.output = self.observation = None
        self.codec = _SequentialPublicTextSubjectCodec()
        self.plan = seal_conversation_construction(
            prepared=prepared, review=self.review, invocation_id=self.invocation_id
        )
        self.reviews.claim_execution(self.approval, claimed=self.turn, owner=self)
        self.require_current()

    def require_current(self):
        self.prepared.require_current()
        self.reviews.require_approved(self.approval, claimed=self.turn, execution_owner=self)
        challenge = read_durable_sequential_run_challenge(
            app_home=self.home,
            challenge_id=self.prepare_result.challenge_packet.challenge_id,
            storage_provider=self._storage_provider,
            expected_history=self._expected_history,
        )
        if (
            challenge is None
            or challenge.payload["plan_commitment"] != (self.prepare_result.plan_commitment)
            or challenge.state.value
            not in ({"consumed"} if self.response is not None else {"prepared", "approved"})
        ):
            raise ValueError(_UNAVAILABLE)
        if self.response is not None:
            require_proven_sequential_completion(
                app_home=self.home,
                response=self.response,
                invocation_id=self.invocation_id,
                execution_profile=self.turn.execution_profile,
                bound_turn_id=self.turn.turn_id,
                storage_provider=self._storage_provider,
                expected_history=self._expected_history,
            )
            inspected = inspect_agent_run_by_profile(
                self.home,
                self.response.payload["job_id"],
                after_sequence=0,
                page_limit=256,
                storage_provider=self._storage_provider,
                expected_history=self._expected_history,
            ).sequential_inspection
            if (
                inspected is None
                or inspected.record is None
                or (
                    inspected.record["observation_lane_state"] != self.observation
                    or self.observation
                    not in {"disabled", "succeeded", "failed", "outcome_unknown"}
                )
            ):
                raise ValueError(_UNAVAILABLE)

    def current(self, plan):
        try:
            if plan is not self.plan or current_thread() is not self.thread:
                raise ValueError(_UNAVAILABLE)
            self.require_current()
            return ConstructionAdmissionReason.CURRENT
        except Exception:
            return ConstructionAdmissionReason.UNAVAILABLE

    def revalidate(self, check):
        if check.stage not in self.plan.stages:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        return self.current(check.plan)

    def construct(self, result):
        if self.started or current_thread() is not self.thread:
            raise ValueError(_UNAVAILABLE)
        self.started = True
        if type(result) is not AgentRunSequentialCommandResult or (
            result.state is not AgentRunSequentialCommandResultState.SUCCEEDED
            or result.response is None
            or result.invocation_id != self.invocation_id
            or result.challenge_id != self.prepare_result.challenge_packet.challenge_id
            or result.job_id != result.response.payload["job_id"]
            or result.run_id != result.response.payload["run_id"]
        ):
            raise ValueError(_UNAVAILABLE)
        self.response = result.response
        self.observation = result.observation_lane_state.value
        authority = _ConstructionHostAuthority(
            initiator=self.plan.initiator, binding=self.plan.source.authority, revalidator=self
        )
        try:
            self.require_current()
            flow = _prepare_construction_flow(
                plan=self.plan,
                execution_id=ConstructionExecutionId(self.invocation_id),
                source=_BoundConstructionSource(self.plan.source, _Source(self)),
                gate=_BoundConstructionGate(self.plan.gate, _Gate(self)),
                sink=_BoundConstructionSink(self.plan.sink, _Sink(self)),
                codec=self.codec,
                operators=_seal_response_construction_operators(
                    plan=self.plan,
                    preflight=self.prepared.preflight,
                    codec=self.codec,
                    authority=authority,
                ),
                claims=_ConstructionFlowClaimRegistry(),
                runtime_fence=self.prepared.preflight._runtime_fence,
            )
            flow.evaluate()
            if self.output is None:
                raise ValueError(_UNAVAILABLE)
            output, self.output = self.output, None
            return output
        except Exception:
            self.response = self.output = None
            raise ValueError(_UNAVAILABLE) from None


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
        return _CapturedConstructionCandidate(
            source_binding_commitment=owner.plan.source_binding_commitment,
            source_result_commitment=Sha256Digest(
                "sha256:" + sha256(canonical_json_bytes(owner.response.payload)).hexdigest()
            ),
            snapshot=owner.codec.decode_response(
                {
                    "schema_version": 1,
                    "blocks": owner.response.payload["output"],
                }
            ),
        )


class _Gate(_Adapter):
    def __init__(self, owner):
        super().__init__(owner, owner.plan.gate)

    def evaluate(self, snapshot):
        self.owner.codec.validate_snapshot(snapshot)
        message_content_bytes_from_text_blocks(
            tuple(block["text"] for block in json.loads(snapshot.payload)["blocks"])
        )
        self.owner.require_current()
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
        owner.output = ConstructedConversationOutput(
            guard=_GUARD, owner=owner, blocks=json.loads(snapshot.payload)["blocks"]
        )
        return _ConstructionSinkResult(ConstructionSinkState.SUCCEEDED)
