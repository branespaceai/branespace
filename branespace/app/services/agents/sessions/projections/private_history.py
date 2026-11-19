"""Bounded service-owned text under the caller's current private authority."""

from branespace.app.services.agents.runs.managed.operation import read_managed_operation
from branespace.app.services.agents.runs.managed.turns import ManagedTurnUnavailable
from branespace.app.services.agents.sessions.context.history import (
    _materialize_bounded_conversation_history,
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
    CONVERSATION_HISTORY_PAGE_SIZE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_EXECUTION_PROFILE,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.agent_runs import validate_agent_run_facts


def read_private_history_in_transaction(
    *,
    session,
    transaction_scope,
    principal_scope,
    conversation_id,
    store_id,
    history_id,
    before_sequence=None,
) -> PrivateConversationHistory:
    """No current effect grant or provider activation is required to read history.

    Membership, namespace admission and DTO materialization share the caller's
    transaction. Bodies come from exact parent references in the selected
    database; this API accepts no client path or arbitrary object ID.
    """
    record = get_private_conversation_in_transaction(
        session=session,
        transaction_scope=transaction_scope,
        principal_scope=principal_scope,
        conversation_id=conversation_id,
    )
    if record is None:
        raise AgentSessionNotFound("agent session was not found.")
    turns = session.turns.history_before(
        conversation_id=conversation_id,
        before_sequence=before_sequence,
        limit=CONVERSATION_HISTORY_PAGE_SIZE,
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
        try:
            operation = read_managed_operation(session, transaction_scope, job_id=turn.job_id)
        except ManagedTurnUnavailable:
            raise AgentSessionUnavailable("Conversation history facts are unavailable.") from None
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
        candidates.append(candidate)
    materialized, selected = _materialize_bounded_conversation_history(
        branes=session.branes,
        relations=session.relations,
        objects=session.structured_content,
        conversation_id=conversation_id,
        candidates=candidates,
        creation_events=session.events,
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
        len(turns) == CONVERSATION_HISTORY_PAGE_SIZE,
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
