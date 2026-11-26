"""Exact model-input lineage proof and recording within the caller-owned transaction."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.agents.conversations.messages.message_graph import (
    MessageGraphWriteError,
    PreparedModelInputLineage,
    record_message_model_invocation_relations_in_current_transaction,
)
from branespace.app.services.agents.sessions.context.history import (
    _require_history_candidate_graphs,
)
from branespace.app.services.agents.sessions.context.selection import read_context_selection
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_OPERATION_ERRORS,
    AGENT_SESSION_ACTOR_ID,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContractValidationError,
    AgentRunInitiator,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_INVOKE_COMMAND,
    agent_run_execution_profile_uses_conversation_history,
)
from branespace.kernel.domain.agents.sessions.history import (
    ConversationHistoryTurnCandidate,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnValidationError,
    turn_event_payload,
    validate_uuid,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationEventStore
from branespace.kernel.ports.agents.direct_turns import DirectConversationTurnStore
from branespace.kernel.ports.extensions.runtime import RuntimeStore
from branespace.kernel.ports.governance.command_idempotency import CommandIdempotencyRegistry
from branespace.kernel.ports.substrate.branes import BraneStore
from branespace.kernel.ports.substrate.events import EventReadWindow
from branespace.kernel.ports.substrate.relations import RelationStore
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.agent_runs import (
    AgentRunLifecycleIdentity,
    validate_agent_run_facts,
)
from branespace.kernel.services.agent_runs.event_candidates import read_windows
from branespace.kernel.services.branes.service import BraneRegistryService

_VALIDATE_AGENT_RUN_FACTS = validate_agent_run_facts


@dataclass(frozen=True, slots=True)
class ModelLineageParticipants:
    """Exact stores supplied by the owner of the current transaction."""

    idempotency: CommandIdempotencyRegistry
    runtime: RuntimeStore
    branes: BraneStore
    relations: RelationStore
    read_graph_counts: Callable[..., tuple[int, int] | None] | None = None
    read_generation_use: Callable | None = None
    read_answer_inputs: Callable | None = None
    read_answer_with_dispatch: Callable | None = None
    read_answer_publication: Callable | None = None
    read_answer_history: Callable | None = None
    selected_history: tuple = ()


def _validated_model_input_lineage(
    *,
    submitted_message_id: str,
    terminal_event_id: str | None,
    history_message_ids: Sequence[str],
    terminal_required: bool,
) -> tuple[str | None, tuple[str, ...]]:
    if isinstance(history_message_ids, str | bytes | bytearray):
        raise AgentSessionConflict("model input lineage is invalid.")
    try:
        history = tuple(
            validate_uuid("model_input_message_id", value) for value in history_message_ids
        )
    except TypeError as exc:
        raise AgentSessionConflict("model input lineage is invalid.") from exc
    if len(set(history)) != len(history) or submitted_message_id in history:
        raise AgentSessionConflict("model input lineage is invalid.")
    if terminal_event_id is None:
        if terminal_required or history:
            raise AgentSessionConflict("model invocation terminal lineage is incomplete.")
        return None, ()
    terminal = validate_uuid(
        "model_invocation_terminal_event_id",
        terminal_event_id,
    )
    return terminal, (*history, submitted_message_id)


def _record_model_input_lineage(
    *,
    participants: ModelLineageParticipants,
    events: ConversationEventStore,
    turns: DirectConversationTurnStore,
    registry: BraneRegistryService,
    scope,
    current: AgentSessionTurnRecord,
    claimed: AgentSessionTurnRecord,
    terminal_event_id: str | None,
    message_ids: tuple[str, ...],
    agent_run_invocation_id: str | None,
    job_id: str | None,
    run_id: str | None,
    move_id: str | None,
    agent_run_authority_scope: str | None,
    expected_agent_run_state: str | None,
    actor_id: str | None,
    with_answer=False,
):
    if terminal_event_id is None:
        if message_ids:
            raise AgentSessionConflict("model input lineage is invalid.")
        return ()
    _require_exact_model_input_lineage_facts(
        participants,
        events=events,
        turns=turns,
        current=current,
        claimed=claimed,
        terminal_event_id=terminal_event_id,
        message_ids=message_ids,
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        agent_run_authority_scope=agent_run_authority_scope,
        expected_agent_run_state=expected_agent_run_state,
    )
    # The submitted answer owns the immediately following canonical graph.
    # Large history sets retain the chunked relation writer.
    if with_answer and len(message_ids) <= 25:
        supports = getattr(registry, "supports_preceding_relations", None)
        if callable(supports) and supports(scope) is True:
            return PreparedModelInputLineage(
                message_ids,
                terminal_event_id,
                CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
                actor_id,
            )
    try:
        return record_message_model_invocation_relations_in_current_transaction(
            registry=registry,
            scope=scope,
            message_ids=message_ids,
            terminal_event_id=terminal_event_id,
            relation_type=CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
            actor_id=actor_id,
        )
    except MessageGraphWriteError:
        raise
    except TransactionOutcomeUnknownError:
        raise
    except _SESSION_OPERATION_ERRORS as exc:
        raise AgentSessionUnavailable("model input lineage could not be recorded.") from exc


def _require_exact_model_input_lineage_facts(
    participants: ModelLineageParticipants,
    *,
    events: ConversationEventStore,
    turns: DirectConversationTurnStore,
    current: AgentSessionTurnRecord,
    claimed: AgentSessionTurnRecord,
    terminal_event_id: str,
    message_ids: tuple[str, ...],
    agent_run_invocation_id: str | None,
    job_id: str | None,
    run_id: str | None,
    move_id: str | None,
    agent_run_authority_scope: str | None,
    expected_agent_run_state: str | None,
) -> None:
    """Prove the exact terminal, turn ancestry, and selected message batch.

    This runs inside the same admitted transaction that writes the all-or-none
    ADR-105 relation batch.  Caller-supplied terminal and message identities
    are therefore claims to be proved from canonical durable facts, never
    authority for creating lineage.
    """

    if any(value is None for value in (agent_run_invocation_id, job_id, run_id, move_id)):
        raise AgentSessionConflict("model input lineage durable facts are incomplete.")
    assert agent_run_invocation_id is not None
    assert job_id is not None
    assert run_id is not None
    assert move_id is not None
    try:
        exact_agent_run_invocation_id = validate_uuid(
            "agent_run_invocation_id",
            agent_run_invocation_id,
        )
        exact_job_id = validate_uuid("job_id", job_id)
        exact_run_id = validate_uuid("run_id", run_id)
        exact_move_id = validate_uuid("move_id", move_id)
    except AgentSessionTurnValidationError as exc:
        raise AgentSessionConflict("model input lineage durable identities are invalid.") from exc
    if expected_agent_run_state not in {None, "completed", "failed"}:
        raise AgentSessionConflict("Agent Run terminal expectation is invalid.")
    try:
        dispatch_scope = CommandIdempotencyScope(
            command_name=AGENT_RUN_INVOKE_COMMAND,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope=agent_run_authority_scope,
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            requested_provider_id=current.selection.agent_provider_id,
        )
    except CommandIdempotencyValidationError as exc:
        raise AgentSessionConflict("Agent Run dispatch identity is invalid.") from exc

    from branespace.kernel.ports.models.context_journal import TurnAnswerInputs
    from branespace.kernel.services.agent_runs.facts import AgentRunFactValidationResult

    locator = AgentRunLifecycleIdentity(
        exact_agent_run_invocation_id, exact_job_id, exact_run_id, exact_move_id
    )
    history_profile = agent_run_execution_profile_uses_conversation_history(
        current.execution_profile
    )
    dispatch_key = f"agent-session-turn-{current.turn_id}"
    acquired = None
    if (
        history_profile
        and participants.read_answer_publication is not None
        and validate_agent_run_facts is _VALIDATE_AGENT_RUN_FACTS
    ):
        arguments = (
            current.conversation_id,
            current.turn_id,
            terminal_event_id,
            locator,
            participants.idempotency,
            dispatch_scope,
            dispatch_key,
        )
        combined = NotImplemented
        candidates = participants.selected_history
        if (
            participants.read_answer_history is not None
            and type(candidates) is tuple
            and 0 < len(candidates) <= 512
            and all(type(item) is ConversationHistoryTurnCandidate for item in candidates)
        ):
            from branespace.app.services.agents.sessions.context.history import (
                history_graph_request,
            )

            try:
                turn_ids = tuple(validate_uuid("turn_id", item.turn_id) for item in candidates)
                required, selectors, expected = history_graph_request(
                    current.conversation_id, candidates
                )
            except AgentSessionUnavailable, ValueError, TypeError:
                pass  # The writer can recover every selector from the durable selection below.
            else:
                combined = participants.read_answer_history(
                    *arguments,
                    turn_ids=turn_ids,
                    graph=(tuple(dict.fromkeys(required)), selectors, expected),
                )
        if combined is NotImplemented:
            combined = participants.read_answer_publication(*arguments)
        if (
            type(combined) is tuple
            and len(combined) == 3
            and type(combined[0]) is AgentRunFactValidationResult
            and type(combined[1]) is TurnAnswerInputs
        ):
            facts, acquired, dispatch_record = combined
    if acquired is None:
        facts = validate_agent_run_facts(
            runtime=participants.runtime,
            events=events,
            relations=participants.relations,
            job_id=exact_job_id,
            locator=locator,
        )
    terminal_event = facts.terminal_event
    if terminal_event is None or terminal_event.id != terminal_event_id:
        terminal_event = events.get_event(terminal_event_id)
    if terminal_event is None:
        raise AgentSessionConflict("model invocation terminal fact does not exist.")
    try:
        terminal_payload = parse_model_invocation_terminal_payload(terminal_event.payload)
    except ModelInvocationValidationError as exc:
        raise AgentSessionConflict("model invocation terminal fact is malformed.") from exc
    expected_terminal_type = {
        "completed": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        "failed": MODEL_INVOCATION_FAILED_EVENT_TYPE,
        "response_invalid": MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    }[terminal_payload["terminal_state"]]
    if (
        terminal_event.event_type != expected_terminal_type
        or terminal_event.source != MODEL_INVOCATION_EVENT_SOURCE
        or terminal_event.actor_id != current.selection.agent_provider_plugin_id
        or terminal_payload["caller_plugin_id"] != current.selection.agent_provider_plugin_id
        or terminal_payload["selected_provider_id"] != current.selection.model_provider_id
        or terminal_payload["selected_provider_plugin_id"]
        != current.selection.model_provider_plugin_id
        or terminal_payload["selected_model_id"] != current.selection.model_id
    ):
        raise AgentSessionConflict("model invocation terminal binding is invalid.")

    try:
        if (
            acquired is None
            and history_profile
            and participants.read_answer_with_dispatch is not None
        ):
            combined = participants.read_answer_with_dispatch(
                current.conversation_id,
                current.turn_id,
                terminal_event.id,
                terminal_payload["invocation_id"],
                participants.idempotency,
                dispatch_scope,
                dispatch_key,
            )
            if (
                type(combined) is tuple
                and len(combined) == 2
                and type(combined[0]) is TurnAnswerInputs
            ):
                acquired, dispatch_record = combined
        if acquired is None:
            dispatch_record = participants.idempotency.get(
                scope=dispatch_scope, idempotency_key=dispatch_key
            )
    except CommandIdempotencyValidationError as exc:
        raise AgentSessionConflict("Agent Run dispatch identity is invalid.") from exc
    if (
        dispatch_record is None
        or dispatch_record.invocation_id != exact_agent_run_invocation_id
        or dispatch_record.selected_provider_id != current.selection.agent_provider_id
    ):
        raise AgentSessionConflict("Agent Run dispatch identity is invalid.")
    if acquired is None and history_profile and participants.read_answer_inputs is not None:
        combined = participants.read_answer_inputs(
            current.conversation_id,
            current.turn_id,
            terminal_event.id,
            terminal_payload["invocation_id"],
        )
        if type(combined) is TurnAnswerInputs:
            acquired = combined
    turn_events = (
        acquired.turn_events
        if acquired is not None
        else read_windows(
            events.read_event_windows,
            (
                EventReadWindow(
                    (
                        AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
                        AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
                    ),
                    256,
                    turn_id=current.turn_id,
                ),
            ),
        )
    )
    dispatch_events = tuple(
        event
        for event in turn_events
        if event.event_type == AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE
        and event.payload.get("turn_id") == current.turn_id
        and event.payload.get("generation_id") == claimed.claimed_generation_id
    )
    if len(dispatch_events) != 1:
        raise AgentSessionConflict("turn dispatch ancestry is invalid.")
    dispatch_event = dispatch_events[0]
    expected_dispatch_payload = turn_event_payload(
        {
            "turn_id": current.turn_id,
            "conversation_id": current.conversation_id,
            "generation_id": claimed.claimed_generation_id,
            "previous_revision": claimed.revision - 1,
        }
    )
    if (
        dispatch_event.id != claimed.latest_event_id
        or dispatch_event.sequence != claimed.latest_event_sequence
        or dispatch_event.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or dispatch_event.actor_id != AGENT_SESSION_ACTOR_ID
        or dispatch_event.payload != expected_dispatch_payload
        or terminal_event.sequence <= dispatch_event.sequence
    ):
        raise AgentSessionConflict("turn dispatch ancestry is invalid.")

    if (
        not facts.is_valid
        or facts.validation_state not in {"completed", "failed"}
        or (
            expected_agent_run_state is not None
            and facts.validation_state != expected_agent_run_state
        )
        or facts.errors
        or facts.job is None
        or facts.run is None
        or facts.move is None
        or facts.job.id != exact_job_id
        or facts.run.id != exact_run_id
        or facts.move.id != exact_move_id
        or facts.agent_run_invocation_id != exact_agent_run_invocation_id
        or facts.intent_event is None
        or facts.terminal_event is None
        or facts.terminal_event.id != terminal_event.id
        or facts.terminal_event.sequence != terminal_event.sequence
        or facts.relation is None
        or facts.outer_trace_event is None
    ):
        raise AgentSessionConflict("model invocation terminal ancestry is invalid.")
    expected_final_dispatch_state = (
        CommandIdempotencyRecordState.COMPLETED
        if facts.validation_state == "completed"
        else CommandIdempotencyRecordState.FAILED
    )
    assert facts.outer_trace_event is not None
    dispatch_finalization_is_uncertain = (
        expected_agent_run_state is None
        and dispatch_record.state is CommandIdempotencyRecordState.IN_PROGRESS
        and dispatch_record.trace_event_id is None
        and dispatch_record.trace_event_sequence is None
    )
    dispatch_finalization_matches = (
        dispatch_record.state is expected_final_dispatch_state
        and dispatch_record.trace_event_id == facts.outer_trace_event.id
        and dispatch_record.trace_event_sequence == facts.outer_trace_event.sequence
    )
    if not (dispatch_finalization_matches or dispatch_finalization_is_uncertain):
        raise AgentSessionConflict("Agent Run dispatch terminal identity is invalid.")
    try:
        expected_initiator = AgentRunInitiator.for_local_operator(
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN
        )
        durable_initiator = AgentRunInitiator.from_payload(facts.job.payload.get("initiator"))
    except AgentRunContractValidationError as exc:
        raise AgentSessionConflict("Agent Run initiator ancestry is invalid.") from exc
    if (
        durable_initiator != expected_initiator
        or facts.job.payload.get("agent_provider_id") != current.selection.agent_provider_id
        or facts.job.payload.get("agent_provider_plugin_id")
        != current.selection.agent_provider_plugin_id
        or facts.job.payload.get("execution_profile") != current.execution_profile
        or facts.move.payload.get("agent_provider_id") != current.selection.agent_provider_id
        or facts.move.payload.get("agent_provider_plugin_id")
        != current.selection.agent_provider_plugin_id
        or facts.move.payload.get("model_provider_id") != current.selection.model_provider_id
        or facts.move.payload.get("model_provider_plugin_id")
        != current.selection.model_provider_plugin_id
        or facts.move.payload.get("selected_model_id") != current.selection.model_id
        or facts.move.payload.get("execution_profile") != current.execution_profile
        or facts.intent_event.sequence <= dispatch_event.sequence
    ):
        raise AgentSessionConflict("Agent Run binding ancestry is invalid.")

    context_events = tuple(
        event
        for event in turn_events
        if event.event_type == AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE
        and event.payload.get("turn_id") == current.turn_id
    )
    if not history_profile:
        if context_events or message_ids != (current.submitted_message_id,):
            raise AgentSessionConflict("model input lineage selection is invalid.")
        return
    if len(context_events) != 1:
        raise AgentSessionConflict("conversation context selection fact is invalid.")
    context_event = context_events[0]
    try:
        context_payload = read_context_selection(
            events, context_event, _window=None if acquired is None else acquired.selection_window
        )
    except AgentSessionTurnValidationError as exc:
        raise AgentSessionConflict("conversation context selection fact is malformed.") from exc
    if (
        context_event.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or context_event.actor_id != AGENT_SESSION_ACTOR_ID
        or context_payload["turn_id"] != current.turn_id
        or context_payload["conversation_id"] != current.conversation_id
        or context_payload["execution_profile"] != current.execution_profile
        or context_payload["agent_provider_id"] != current.selection.agent_provider_id
        or context_payload["agent_provider_plugin_id"] != current.selection.agent_provider_plugin_id
        or context_payload["candidate_watermark"] != current.accepted_event_sequence
        or not dispatch_event.sequence < context_event.sequence < facts.intent_event.sequence
    ):
        raise AgentSessionConflict("conversation context selection binding is invalid.")

    selected_message_ids: list[str] = []
    pairs = context_payload.get("selected_turns", context_payload.get("selected_pairs", []))
    selected = turns.get_many(
        tuple(pair["turn_id"] for pair in pairs), conversation_id=current.conversation_id
    )
    candidates = []
    for pair, prior in zip(pairs, selected, strict=True):
        if (
            prior is None
            or prior.conversation_id != current.conversation_id
            or prior.state.value != pair.get("state", "completed")
            or prior.accepted_event_sequence != pair["accepted_event_sequence"]
            or prior.submitted_message_id != pair["submitted_message_id"]
            or prior.submitted_content_object_id != pair["submitted_content_object_id"]
            or prior.output_message_id != pair["output_message_id"]
            or prior.output_content_object_id != pair["output_content_object_id"]
        ):
            raise AgentSessionConflict("selected conversation history turn is invalid.")
        candidates.append(
            ConversationHistoryTurnCandidate(
                turn_id=prior.turn_id,
                state=prior.state,
                accepted_event_sequence=prior.accepted_event_sequence,
                submitted_message_id=prior.submitted_message_id,
                submitted_content_object_id=prior.submitted_content_object_id,
                output_message_id=prior.output_message_id,
                output_content_object_id=prior.output_content_object_id,
            )
        )
        selected_message_ids.append(prior.submitted_message_id)
        if prior.output_message_id is not None:
            selected_message_ids.append(prior.output_message_id)
    _require_history_candidate_graphs(
        branes=participants.branes,
        relations=participants.relations,
        conversation_id=current.conversation_id,
        candidates=tuple(candidates),
        read_graph_counts=participants.read_graph_counts,
    )
    from branespace.app.services.models.context.readback import require_recorded_generation_use

    if require_recorded_generation_use(
        events=events,
        relations=participants.relations,
        branes=participants.branes,
        terminal=terminal_event,
        conversation_id=current.conversation_id,
        turn_id=current.turn_id,
        source_message_ids=tuple(selected_message_ids),
        read_generation_use=participants.read_generation_use,
        observed_use=None if acquired is None else acquired.generation_use,
        generation_window=None if acquired is None else acquired.generation_window,
    ):
        if message_ids != (current.submitted_message_id,):
            raise AgentSessionConflict(
                "derived input cannot be recorded as original message input."
            )
        return
    if message_ids != (*selected_message_ids, current.submitted_message_id):
        raise AgentSessionConflict("model input lineage does not match durable selection.")
