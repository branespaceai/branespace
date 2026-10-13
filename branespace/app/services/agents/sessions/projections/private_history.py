"""Bounded service-owned text under the caller's current private authority."""

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from branespace.app.services.agents.runs.managed.operation import read_managed_operation
from branespace.app.services.agents.runs.managed.turns import ManagedTurnUnavailable
from branespace.app.services.agents.sessions.context.history import (
    _materialize_bounded_conversation_history,
    _require_history_candidate_graph,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionNotFound,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    get_private_conversation_in_transaction,
)
from branespace.kernel.domain.agents.sessions.history import (
    ConversationHistoryTurnCandidate,
    PrivateConversationHistory,
    PrivateHistoryTurn,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
    AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_EXECUTION_PROFILE,
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.agent_runs import validate_agent_run_facts
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


def read_private_history_in_transaction(
    *,
    session,
    transaction_scope,
    principal_scope,
    conversation_id,
    store_id,
    history_id,
    objects,
    before_sequence=None,
) -> PrivateConversationHistory:
    """No current effect grant or provider activation is required to read history.

    Membership, namespace admission and DTO materialization share the caller's
    transaction. Objects are the explicitly supplied service custody; this API
    accepts no client path, arbitrary object ID or plugin-private file request.
    """
    record = get_private_conversation_in_transaction(
        session=session,
        transaction_scope=transaction_scope,
        principal_scope=principal_scope,
        conversation_id=conversation_id,
    )
    if record is None:
        raise AgentSessionNotFound("agent session was not found.")
    if objects is None:
        raise AgentSessionUnavailable("Service conversation object custody is unavailable.")
    turns = session.turns.history_before(
        conversation_id=conversation_id,
        before_sequence=before_sequence,
        limit=AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
    )
    candidates = []
    for turn in turns:
        if (
            turn.conversation_id != conversation_id
            or turn.command_origin != "managed.http"
            or turn.execution_profile
            not in (AGENT_SESSION_EXECUTION_PROFILE, AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE)
            or turn.web_presenter_session_id is not None
            or turn.state not in {"completed", "failed"}
            or turn.job_id is None
        ):
            raise AgentSessionUnavailable("This conversation history profile is unavailable.")
        candidate = ConversationHistoryTurnCandidate(
            turn.turn_id,
            turn.accepted_event_sequence,
            turn.submitted_message_id,
            turn.submitted_content_object_id,
            turn.output_message_id,
            turn.output_content_object_id,
            turn.state,
        )
        # The extra row only establishes truncation; it is never disclosed.
        if len(candidates) < AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT:
            try:
                operation = read_managed_operation(session, transaction_scope, job_id=turn.job_id)
            except ManagedTurnUnavailable:
                raise AgentSessionUnavailable(
                    "Conversation history facts are unavailable."
                ) from None
            origin = operation.origin
            if (
                operation.turn != turn
                or origin.principal_id != principal_scope.principal_id
                or origin.private_space_id != principal_scope.private_space_id
                or origin.store_id != store_id
            ):
                raise AgentSessionUnavailable("Conversation history authority is inconsistent.")
            _require_history_lineage(
                session,
                transaction_scope,
                turn,
                origin.history_id,
                store_id=store_id,
                history_id=history_id,
            )
            facts = validate_agent_run_facts(
                runtime=session.runtime,
                events=session.events,
                relations=session.relations,
                job_id=turn.job_id,
            )
            if facts.validation_state != turn.state or facts.errors:
                raise AgentSessionUnavailable("Conversation history lifecycle is inconsistent.")
            _require_canonical_graph(session, conversation_id, candidate)
        candidates.append(candidate)
    materialized, selected = _materialize_bounded_conversation_history(
        branes=session.branes,
        relations=session.relations,
        objects=objects,
        conversation_id=conversation_id,
        candidates=candidates,
    )
    messages = {message.message_id: message.text_blocks for message in materialized.messages}
    values = tuple(
        PrivateHistoryTurn(
            value["turn_id"],
            value["accepted_event_sequence"],
            value["state"],
            value["submitted_message_id"],
            messages[value["submitted_message_id"]],
            value["output_message_id"],
            messages.get(value["output_message_id"], ()),
        )
        for value in selected
    )
    return PrivateConversationHistory(
        conversation_id,
        values,
        materialized.truncated,
        values[0].accepted_event_sequence if values else None,
    )


def _require_history_lineage(session, scope, turn, fact_history_id, *, store_id, history_id):
    reader = getattr(session, "history", None)
    if reader is None:
        # Personal SQLite has no admitted restore-history reader. It must not
        # interpret a different history as readable merely because IDs exist.
        if fact_history_id != history_id:
            raise AgentSessionUnavailable("Conversation history authority is inconsistent.")
        return
    try:
        current = reader.current(scope=scope)
        if (current.identity.store_id, current.history_id) != (store_id, history_id):
            raise AgentSessionUnavailable("Conversation history authority is inconsistent.")
        # Historical attribution stays unchanged. This proves a retained fact's
        # interval, not permission to resume its work or reuse its old authority.
        reader.require_fact_history(
            fact_history_id,
            turn.accepted_event_sequence,
            last_sequence=turn.latest_event_sequence,
            scope=scope,
        )
    except CoreStorageUnavailable:
        raise AgentSessionUnavailable("Conversation history lineage is unavailable.") from None


def _require_canonical_graph(session, conversation_id, candidate):
    _require_history_candidate_graph(
        branes=session.branes,
        relations=session.relations,
        conversation_id=conversation_id,
        candidate=candidate,
    )
    branes = (
        (conversation_id, CORE_CONVERSATION_BRANE_TYPE),
        (candidate.turn_id, CORE_CONVERSATION_TURN_BRANE_TYPE),
        (candidate.submitted_message_id, CORE_MESSAGE_BRANE_TYPE),
        *(
            ((candidate.output_message_id, CORE_MESSAGE_BRANE_TYPE),)
            if candidate.output_message_id
            else ()
        ),
    )
    for brane_id, brane_type in branes:
        brane = session.branes.get_brane(brane_id)
        require_brane_fact(
            brane,
            None if brane is None else session.events.get_event(brane.source_event_id),
            brane_type=brane_type,
        )
    targets = [(candidate.turn_id, CORE_CONVERSATION_HAS_TURN_RELATION_TYPE)]
    for message_id, relation_type in (
        (candidate.submitted_message_id, CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE),
        (candidate.output_message_id, CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE),
    ):
        if message_id is not None:
            targets.extend(
                (
                    (message_id, relation_type),
                    (message_id, CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE),
                    (message_id, CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE),
                )
            )
    for target_id, relation_type in targets:
        matches = session.relations.list_relations_for_target_by_types(
            target_type="brane",
            target_id=target_id,
            relation_types=(relation_type,),
            limit=2,
        )
        if len(matches) != 1:
            raise AgentSessionUnavailable("Conversation history graph ownership is inconsistent.")
        relation = matches[0]
        require_relation_fact(
            relation,
            session.events.get_event(relation.source_event_id),
            relation_type=relation_type,
            participants=relation.participants,
        )
