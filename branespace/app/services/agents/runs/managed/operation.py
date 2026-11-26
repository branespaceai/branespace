"""Reconstruct exact managed attempt authority from canonical Core facts."""

from dataclasses import dataclass

from branespace.app.services.agents.runs.core.lifecycle import AgentRunLifecycle
from branespace.app.services.agents.runs.managed.turns import (
    ManagedTurnUnavailable,
    read_managed_turn_receipt,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunAuthorityScope,
    AgentRunBinding,
    AgentRunInitiator,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_job_metadata_payload_for_initiator,
    agent_run_model_inference_intent_payload_for_initiator,
    agent_run_move_metadata_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.runs.binding_facts import AgentRunBindingFacts
from branespace.kernel.domain.agents.runs.managed_execution import ManagedAgentRunOrigin
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    EnrolledNodeDenied,
    NodeAuthorityScope,
    PriorAttemptBinding,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    model_invocation_started_payload,
)
from branespace.kernel.ports.substrate.events import EventReadWindow
from branespace.kernel.services.agent_runs.event_candidates import read_windows
from branespace.kernel.services.agent_runs.parent_facts import _read_parent_facts

MANAGED_MODEL_EVIDENCE_CONTRACT = "managed.agent.execution.evidence.v1"


@dataclass(frozen=True, slots=True)
class ManagedOperation:
    facts: AgentRunBindingFacts
    origin: ManagedAgentRunOrigin
    lifecycle: AgentRunLifecycle
    turn: object

    @property
    def authority(self):
        return NodeAuthorityScope(
            self.origin.store_id,
            self.origin.history_id,
            self.origin.context_id,
            PrincipalScope(self.origin.principal_id, self.origin.private_space_id),
        )

    @property
    def attempt_binding(self):
        return PriorAttemptBinding(
            self.authority,
            self.origin.node_id,
            self.origin.operation_id,
            self.origin.attempt_id,
            self.origin.origin_generation_id,
            MANAGED_MODEL_EVIDENCE_CONTRACT,
        )

    def intent_payload(self, child_id):
        facts, lifecycle = self.facts, self.lifecycle
        return agent_run_model_inference_intent_payload_for_initiator(
            agent_run_invocation_id=self.origin.operation_id,
            child_model_invocation_id=child_id,
            job_id=lifecycle.job_id,
            run_id=lifecycle.run_id,
            move_id=lifecycle.move_id,
            initiator=facts.initiator,
            agent_provider_id=facts.agent_provider_id,
            agent_provider_plugin_id=facts.agent_provider_plugin_id,
            model_provider_id=facts.model_provider_id,
            model_provider_plugin_id=facts.model_provider_plugin_id,
            selected_model_id=facts.selected_model_id,
            binding_digest=facts.binding.digest,
            agent_authority_scope_digest=facts.authority_scope.digest,
            model_authority_scope_digest=facts.model_authority_scope.digest,
            execution_profile=facts.execution_profile,
            request_schema_id=(
                MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
                if facts.execution_profile == AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE
                else MODEL_INFER_REQUEST_SCHEMA_ID
            ),
        )


def read_managed_operation(session, scope, *, job_id):
    """Read canonical attribution without requiring present-day user membership.

    This is not an authentication gate. New work still requires live membership;
    prior-attempt intake instead requires the independently retained credential.
    """
    session.require_participants(scope)
    parent, errors = _read_parent_facts(
        runtime=session.runtime, events=session.events, job_id=job_id
    )
    if parent is None or errors:
        raise ManagedTurnUnavailable("Canonical managed lifecycle is unavailable.")
    try:
        initiator = AgentRunInitiator.from_payload(parent.job_metadata["initiator"])
        origin = ManagedAgentRunOrigin.from_payload(initiator.payload["managed"])
        turn = session.turns.get(origin.turn_id)
        if turn is None:
            raise ValueError
        authority = NodeAuthorityScope(
            origin.store_id,
            origin.history_id,
            origin.context_id,
            PrincipalScope(origin.principal_id, origin.private_space_id),
        )
        accepted_origin, accepted = read_managed_turn_receipt(
            session,
            turn,
            authority=authority,
            node_id=origin.node_id,
        )
        if accepted_origin != origin:
            raise ValueError
        facts = AgentRunBindingFacts(
            initiator,
            AgentRunBinding.from_payload(accepted.payload["binding"]),
            AgentRunAuthorityScope.from_payload(accepted.payload["agent_authority_scope"]),
            ModelInferenceAuthorityScope.from_payload(accepted.payload["model_authority_scope"]),
        )
        if accepted.payload["binding_digest"] != facts.binding.digest:
            raise ValueError
        expected_job = agent_run_job_metadata_payload_for_initiator(
            agent_run_invocation_id=origin.operation_id,
            initiator=initiator,
            agent_provider_id=facts.agent_provider_id,
            agent_provider_plugin_id=facts.agent_provider_plugin_id,
            binding_digest=facts.binding.digest,
            agent_authority_scope_digest=facts.authority_scope.digest,
            execution_profile=facts.execution_profile,
        )
        expected_move = agent_run_move_metadata_payload(
            agent_run_invocation_id=origin.operation_id,
            agent_provider_id=facts.agent_provider_id,
            agent_provider_plugin_id=facts.agent_provider_plugin_id,
            model_provider_id=facts.model_provider_id,
            model_provider_plugin_id=facts.model_provider_plugin_id,
            selected_model_id=facts.selected_model_id,
            binding_digest=facts.binding.digest,
            model_authority_scope_digest=facts.model_authority_scope.digest,
            execution_profile=facts.execution_profile,
        )
        if parent.job_metadata != expected_job or parent.move_metadata != expected_move:
            raise ValueError
    except KeyError, ValueError, TypeError:
        raise ManagedTurnUnavailable("Canonical managed binding facts are inconsistent.") from None
    return ManagedOperation(
        facts,
        origin,
        AgentRunLifecycle(parent.job.id, parent.run.id, parent.move.id),
        turn,
    )


class ManagedAgentAttemptOwner:
    """The claimed origin Engine attempt exists before its first callback/effect."""

    def __init__(self, session, *, job_id):
        self.session = session
        self.job_id = job_id

    def require_dispatched_attempt(self, binding, *, scope):
        operation = read_managed_operation(self.session, scope, job_id=self.job_id)
        if binding != operation.attempt_binding:
            raise EnrolledNodeDenied("Managed attempt binding differs from canonical admission.")

    def require_custody_disposition(self, binding, *, disposition, scope):
        self.require_dispatched_attempt(binding, scope=scope)
        operation = read_managed_operation(self.session, scope, job_id=self.job_id)
        if disposition != "settled" or operation.turn.state not in {"completed", "failed"}:
            raise EnrolledNodeDenied("Managed attempt has no proven custody settlement.")
        from branespace.kernel.services.agent_runs.facts import validate_agent_run_facts

        facts = validate_agent_run_facts(
            runtime=self.session.runtime,
            events=self.session.events,
            relations=self.session.relations,
            job_id=self.job_id,
        )
        if facts.validation_state != operation.turn.state:
            raise EnrolledNodeDenied("Managed attempt settlement does not match canonical facts.")


class ManagedModelAttemptOwner(ManagedAgentAttemptOwner):
    """Additional model-child facts are required before accepting model evidence."""

    def require_dispatched_attempt(self, binding, *, scope):
        super().require_dispatched_attempt(binding, scope=scope)
        operation = read_managed_operation(self.session, scope, job_id=self.job_id)
        intents = tuple(
            event
            for event in read_windows(
                self.session.events.read_event_windows,
                (
                    EventReadWindow(
                        (AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,),
                        256,
                        agent_run_invocation_id=operation.origin.operation_id,
                    ),
                ),
            )
            if event.payload.get("agent_run_invocation_id") == operation.origin.operation_id
        )
        if len(intents) != 1:
            raise EnrolledNodeDenied("Managed model attempt has no unique dispatch intent.")
        intent = intents[0]
        child_id = intent.payload.get("child_model_invocation_id")
        if (
            intent.source != AGENT_RUN_EVENT_SOURCE
            or intent.actor_id != operation.facts.agent_provider_plugin_id
            or intent.payload != operation.intent_payload(child_id)
        ):
            raise EnrolledNodeDenied("Managed dispatch intent differs from canonical admission.")
        started = tuple(
            event
            for event in self.session.events.list_events_by_type(
                event_types=(MODEL_INVOCATION_STARTED_EVENT_TYPE,),
                invocation_id=child_id,
            )
            if event.payload.get("invocation_id") == child_id
        )
        model = operation.facts.model_authority_scope
        expected = model_invocation_started_payload(
            invocation_id=child_id,
            command_name="kernel.capability_invocations.invoke",
            command_origin="managed.http",
            caller_plugin_id=operation.facts.agent_provider_plugin_id,
            capability_name="model.infer",
            selected_provider_id=operation.facts.model_provider_id,
            selected_provider_plugin_id=operation.facts.model_provider_plugin_id,
            selected_model_id=operation.facts.selected_model_id,
            request_schema_id=intent.payload["request_schema_id"],
            response_schema_id=MODEL_INFER_RESPONSE_SCHEMA_ID,
            provider_class=model.payload["provider"]["provider_class"],
            data_egress_class=model.payload["data_egress"]["class"],
            connection_type_id=model.payload["connection"]["connection_type_id"],
            authority_scope_schema_id=model.schema_id,
            authority_scope_digest=model.digest,
            payload_persisted=False,
            response_data_persisted=False,
        )
        if (
            len(started) != 1
            or started[0].payload != expected
            or started[0].source != MODEL_INVOCATION_EVENT_SOURCE
            or started[0].actor_id != operation.facts.agent_provider_plugin_id
            or started[0].sequence <= intent.sequence
        ):
            raise EnrolledNodeDenied("Managed model dispatch start is not exact.")
