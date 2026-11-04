"""Canonical Engine completion inside the caller's selected storage transaction."""

from datetime import datetime
from pathlib import Path

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.agents.conversations.messages.message_graph import (
    prepare_text_blocks_content,
    record_message_graph_in_current_transaction,
    record_message_model_invocation_relations_in_current_transaction,
)
from branespace.app.services.agents.runs.core.context import (
    AgentRunBoundModelAttemptResult,
    BoundModelControllerSnapshot,
)
from branespace.app.services.agents.runs.core.terminal_facts import (
    require_closure_eligible_running_facts,
)
from branespace.app.services.agents.runs.core.terminal_values import (
    captured_child_facts_from_attempt,
)
from branespace.app.services.agents.runs.core.terminalization import (
    write_failure_terminal_variant_in_current_transaction,
    write_success_terminal_in_current_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _timestamp_milliseconds,
)
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    _create_relation,
    _participant,
)
from branespace.app.services.governance.managed_access.node_credentials import NodeCredentialProof
from branespace.app.services.models.inference.dtos import BoundModelInferenceInvocationResult
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunProviderResult
from branespace.kernel.domain.agents.runs.agent_run_outcomes import (
    classify_agent_run_handler_outcome,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_GENERATED_BY_AGENT_RUN_RELATION_TYPE,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
    turn_event_payload,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.models.model_inference import ModelInferenceResponse
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.substrate.namespace import ManagedRuntimeHandle
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.agent_runs import captured_child_facts_contradict_durable

from .contracts import OriginEngineResult
from .operation import ManagedAgentAttemptOwner, read_managed_operation
from .turns import ManagedTurnUnavailable, brane_registry, node_registry


def complete_managed_engine_in_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    namespace: ManagedRuntimeHandle,
    app_home: Path,
    job_id: str,
    retained_authority_id: str,
    retained_authority_revision: int,
    evidence_proof: NodeCredentialProof,
    result: OriginEngineResult,
    now: datetime,
) -> AgentSessionTurnRecord:
    """Stage a turn and its canonical lifecycle; caller commits or rolls back.

    Retained evidence authority is independent of current membership and service
    generation. Already-unknown turns remain unknown even after definitive child
    evidence arrives. No effect, lifecycle retry or degraded terminal retry occurs.
    """
    session.require_participants(scope)
    namespace.validate_transaction(session, scope)
    operation = read_managed_operation(session, scope, job_id=job_id)
    if (namespace.stamp.store_id, namespace.stamp.history_id) != (
        operation.origin.store_id,
        operation.origin.history_id,
    ):
        raise ManagedTurnUnavailable("Managed completion target differs.")
    registry = node_registry(session)
    registry.authenticate_prior_attempt(
        retained_authority_id,
        binding=operation.attempt_binding,
        credential_id=evidence_proof.credential_id,
        presented_digest=evidence_proof.presented_digest,
        expected_revision=retained_authority_revision,
        scope=scope,
    )
    owner = ManagedAgentAttemptOwner(session, job_id=job_id)
    owner.require_dispatched_attempt(operation.attempt_binding, scope=scope)
    if operation.turn.state is AgentSessionTurnState.OUTCOME_UNKNOWN:
        return operation.turn
    if operation.turn.state is not AgentSessionTurnState.RUNNING:
        raise ManagedTurnUnavailable("Managed turn no longer accepts Engine completion.")
    durable, _child_invalid = require_closure_eligible_running_facts(
        runtime=session.runtime,
        events=session.events,
        relations=session.relations,
        lifecycle=operation.lifecycle,
        agent_run_invocation_id=operation.origin.operation_id,
    )
    _require_result(result, durable)
    attempt = result.snapshot.attempt
    outcome = classify_agent_run_handler_outcome(
        cardinality_violated=result.snapshot.cardinality_violated,
        attempt_state=None if attempt is None else attempt.attempt_state,
        provider_failed=result.provider_failed,
        provider_result_valid=result.provider_result is not None,
    )
    state = AgentSessionTurnState.OUTCOME_UNKNOWN
    reason = "outcome_unknown"
    output = None
    if outcome.state == "succeeded":
        write_success_terminal_in_current_transaction(
            session=session,
            scope=scope,
            prepared=operation.facts,
            lifecycle=operation.lifecycle,
            agent_run_invocation_id=operation.origin.operation_id,
            attempt=attempt,
        )
        state, reason = AgentSessionTurnState.COMPLETED, "completed"
        stored = prepare_text_blocks_content(result.provider_result.text_outputs)
        output = record_message_graph_in_current_transaction(
            registry=brane_registry(session),
            scope=scope,
            conversation_id=operation.turn.conversation_id,
            content=stored,
            content_store=session.structured_content,
            actor_id=operation.facts.agent_provider_plugin_id,
        )
        _output_relations(session, scope, operation, output.message_id)
    elif outcome.state == "failed":
        captured = captured_child_facts_from_attempt(attempt)
        _trace, reason = write_failure_terminal_variant_in_current_transaction(
            session=session,
            scope=scope,
            prepared=operation.facts,
            lifecycle=operation.lifecycle,
            agent_run_invocation_id=operation.origin.operation_id,
            failure_reason=outcome.failure_reason,
            attempt=attempt,
            include_relation=captured is not None and captured.complete,
            include_trace=True,
        )
        state = AgentSessionTurnState.FAILED
    terminal = None if attempt is None else attempt.terminal_event
    if state is not AgentSessionTurnState.OUTCOME_UNKNOWN and terminal is not None:
        record_message_model_invocation_relations_in_current_transaction(
            registry=brane_registry(session),
            scope=scope,
            message_ids=(operation.turn.submitted_message_id,),
            terminal_event_id=terminal.id,
            relation_type=CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
            actor_id=operation.facts.agent_provider_plugin_id,
        )
    current = _mark_turn(session, scope, operation, output, terminal, state, reason, now)
    if state is not AgentSessionTurnState.OUTCOME_UNKNOWN:
        registry.dispose_custody(
            retained_authority_id,
            disposition="settled",
            owner=owner,
            expected_revision=retained_authority_revision,
            actor_id=operation.facts.agent_provider_plugin_id,
            scope=scope,
        )
    session.require_participants(scope)
    return current


def _require_result(result, durable):
    if (
        type(result) is not OriginEngineResult
        or type(result.snapshot) is not BoundModelControllerSnapshot
    ):
        raise ManagedTurnUnavailable("Managed Engine result is invalid.")
    snapshot = result.snapshot
    if (
        type(result.provider_failed) is not bool
        or type(snapshot.callback_attempt_count) is not int
        or snapshot.callback_attempt_count not in {0, 1}
        or type(snapshot.cardinality_violated) is not bool
        or snapshot.conversation_history_read
        or snapshot.conversation_history_message_ids
        or snapshot.conversation_history_failure_state is not None
        or (
            snapshot.attempt is not None
            and type(snapshot.attempt) is not AgentRunBoundModelAttemptResult
        )
        or (snapshot.callback_attempt_count == 0) != (snapshot.attempt is None)
        or (
            result.provider_result is not None
            and type(result.provider_result) is not AgentRunProviderResult
        )
    ):
        raise ManagedTurnUnavailable("Managed Engine snapshot profile is invalid.")
    if result.provider_result is not None:
        AgentRunProviderResult.from_payload(result.provider_result.payload)
    captured = captured_child_facts_from_attempt(snapshot.attempt)
    if captured is not None and captured.attempt_state == "outcome_unknown":
        # A lost start/result acknowledgement can omit facts actually committed
        # by the service. It cannot attach another child's evidence or turn that
        # uncertainty into a definitive lifecycle closure.
        if durable.child_model_invocation_id not in {None, captured.child_model_invocation_id}:
            raise ManagedTurnUnavailable("Managed uncertain child identity differs.")
        canonical = (
            durable.intent_event,
            durable.started_event,
            durable.terminal_event,
            durable.child_trace_event,
        )
        if any(
            event is not None and event != stored
            for event, stored in zip(captured.events, canonical, strict=True)
        ):
            raise ManagedTurnUnavailable("Managed uncertain child evidence differs.")
    elif captured_child_facts_contradict_durable(durable, captured):
        raise ManagedTurnUnavailable("Managed captured child differs from canonical facts.")
    elif captured is not None:
        if type(snapshot.attempt.provider_result) is not BoundModelInferenceInvocationResult:
            raise ManagedTurnUnavailable("Managed model result contract is invalid.")
        if durable.terminal_event is not None:
            expected_state = {
                "completed": ("succeeded", "succeeded"),
                "failed": ("failed", "provider_failed"),
                "response_invalid": ("response_invalid", "response_invalid"),
            }.get(durable.terminal_event.payload.get("terminal_state"))
            if expected_state != (captured.attempt_state, captured.provider_invocation_state):
                raise ManagedTurnUnavailable(
                    "Managed child outcome differs from canonical terminal."
                )
            provider = snapshot.attempt.provider_result
            trace = durable.child_trace_event
            if (
                trace is None
                or any(
                    getattr(provider, field) != trace.payload[field]
                    for field in (
                        "invocation_state",
                        "invocation_reason",
                        "provider_error_type",
                        "provider_error_reason",
                        "response_error",
                    )
                )
                or (provider.trace_event_id, provider.trace_event_sequence, provider.trace_state)
                != (
                    trace.id,
                    trace.sequence,
                    "recorded",
                )
            ):
                raise ManagedTurnUnavailable(
                    "Managed provider result differs from canonical trace."
                )
            response = provider.response_envelope
            if captured.provider_invocation_state == "succeeded":
                terminal = durable.terminal_event.payload
                if type(response) is not CapabilityInvocationResponseEnvelope or any(
                    getattr(response, field) != terminal[source]
                    for field, source in (
                        ("invocation_id", "invocation_id"),
                        ("provider_id", "selected_provider_id"),
                        ("provider_plugin_id", "selected_provider_plugin_id"),
                        ("capability_name", "capability_name"),
                    )
                ):
                    raise ManagedTurnUnavailable("Managed model response identity differs.")
                ModelInferenceResponse.from_payload(response.data)
            elif response is not None:
                raise ManagedTurnUnavailable("Managed failed model result cannot carry output.")
        canonical = (
            durable.intent_event,
            durable.started_event,
            durable.terminal_event,
            durable.child_trace_event,
        )
        if captured.events != canonical:
            raise ManagedTurnUnavailable("Managed child event contents differ.")


def _output_relations(session, scope, operation, message_id):
    actor = operation.facts.agent_provider_plugin_id
    life = operation.lifecycle
    for relation_type, participants in (
        (
            CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
            (
                _participant("turn", RelationTargetType.BRANE, operation.turn.turn_id, 1),
                _participant("message", RelationTargetType.BRANE, message_id, 2),
            ),
        ),
        (
            CORE_MESSAGE_GENERATED_BY_AGENT_RUN_RELATION_TYPE,
            (
                _participant("message", RelationTargetType.BRANE, message_id, 1),
                _participant("job", RelationTargetType.JOB, life.job_id, 2),
                _participant("run", RelationTargetType.RUN, life.run_id, 3),
                _participant("move", RelationTargetType.MOVE, life.move_id, 4),
            ),
        ),
    ):
        _create_relation(
            brane_registry(session),
            scope,
            relation_type=relation_type,
            participants=participants,
            actor_id=actor,
        )


def _mark_turn(session, scope, operation, output, terminal, state, reason, now):
    turn, life = operation.turn, operation.lifecycle
    values = dict(
        agent_run_invocation_id=operation.origin.operation_id,
        job_id=life.job_id,
        run_id=life.run_id,
        move_id=life.move_id,
        output_message_id=None if output is None else output.message_id,
        output_content_object_id=None if output is None else output.content_object_id,
    )
    event = session.events.append_in_current_transaction(
        scope=scope,
        event_type={
            AgentSessionTurnState.COMPLETED: AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
            AgentSessionTurnState.FAILED: AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
            AgentSessionTurnState.OUTCOME_UNKNOWN: AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
        }[state],
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        actor_id=operation.facts.agent_provider_plugin_id,
        payload=turn_event_payload(
            dict(
                turn_id=turn.turn_id,
                conversation_id=turn.conversation_id,
                previous_revision=turn.revision,
                reason_code=reason,
                model_invocation_terminal_event_id=None if terminal is None else terminal.id,
                model_input_message_ids=[] if terminal is None else [turn.submitted_message_id],
                **values,
            )
        ),
    )
    return session.turns.mark_terminal(
        turn_id=turn.turn_id,
        expected_revision=turn.revision,
        state=state,
        event_id=event.id,
        event_sequence=event.sequence,
        reason_code=reason,
        reason="Core recorded the managed Engine outcome.",
        timestamp=_timestamp_milliseconds(now),
        **values,
    )
