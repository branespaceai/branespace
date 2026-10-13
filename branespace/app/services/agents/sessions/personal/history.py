"""History selection and submitted content under the exact personal turn claim."""

from branespace.app.services.agents.sessions.context.history import (
    _materialize_bounded_conversation_history,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _require_claimed_record,
    _require_current_claim,
)
from branespace.app.services.agents.sessions.personal.projections import (
    candidate,
    require_session,
    turn_view,
)
from branespace.app.services.agents.sessions.personal.storage import (
    personal_operation,
    personal_turn_session,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    agent_run_execution_profile_uses_conversation_history,
)
from branespace.kernel.domain.agents.sessions.context_selection import (
    context_selection_event_payload,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
)


def read_submitted_text_blocks(service, *, claimed, generation_id):
    _require_claimed_record(claimed, generation_id=generation_id)
    with (
        personal_operation("submitted personal content could not be read."),
        personal_turn_session(service._execution, readonly=True) as context,
    ):
        current = context.turns.get(claimed.turn_id)
        _require_current_claim(current, claimed=claimed, generation_id=generation_id)
        view = turn_view(service, context, current)
        if view.submitted_content_error is not None:
            raise AgentSessionUnavailable("submitted turn content is unavailable.")
        return view.submitted_text_blocks


def read_bounded_conversation_history(
    service,
    *,
    claimed,
    generation_id,
    authority_revalidator,
    actor_id,
):
    _require_claimed_record(claimed, generation_id=generation_id)
    if not agent_run_execution_profile_uses_conversation_history(claimed.execution_profile):
        raise AgentSessionConflict(
            "conversation history is unavailable for this execution profile."
        )
    with (
        personal_operation("conversation history could not be selected."),
        personal_turn_session(service._execution) as context,
    ):
        require_session(context, claimed.conversation_id)
        current = context.turns.get(claimed.turn_id)
        _require_current_claim(current, claimed=claimed, generation_id=generation_id)
        # Runtime publication and both exact grants are checked by the
        # trusted invocation owner in this very writer before object access.
        authority_revalidator(context.session, context.scope)
        records = context.turns.history_before(
            conversation_id=claimed.conversation_id,
            before_sequence=claimed.accepted_event_sequence,
            limit=AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
        )
        source, selected_turns = _materialize_bounded_conversation_history(
            branes=context.session.branes,
            relations=context.session.relations,
            objects=LocalObjectStore(root=service.app_home / "objects"),
            conversation_id=claimed.conversation_id,
            candidates=tuple(candidate(record) for record in records),
        )
        context.session.events.append(
            event_type=AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
            actor_id=actor_id,
            source=AGENT_SESSION_TURN_EVENT_SOURCE,
            payload=context_selection_event_payload(
                {
                    "turn_id": claimed.turn_id,
                    "conversation_id": claimed.conversation_id,
                    "execution_profile": claimed.execution_profile,
                    "agent_provider_id": claimed.conversation_authority_agent_provider_id,
                    "agent_provider_plugin_id": claimed.conversation_authority_agent_provider_plugin_id,
                    "candidate_watermark": claimed.accepted_event_sequence,
                    "hard_limit_digest": AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
                    "truncated": source.truncated,
                    "selected_turns": selected_turns,
                }
            ),
        )
    return source
