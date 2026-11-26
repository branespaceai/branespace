"""Bind the approved conversation turn within initial lifecycle consumption.

This is private application composition, not a separate binding command. The
canonical turn state, exact saved selection and approved request must agree.
"""

from __future__ import annotations

from types import FunctionType

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_private_turn_in_session,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnState,
)
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    RelationParticipant,
    RelationTargetType,
    relation_participants_payload,
)
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
    validate_function_tool_turn_run_bound,
)
from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnConsentFacts


class FunctionToolTurnBindingUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("function_tool_turn_binding_unavailable")


def require_unbound_function_tool_turn(connection=None, *, consent, storage):
    try:
        rows = _turn_for_consent(connection, consent, storage=storage)
        turn = rows.turn
        if any(
            getattr(turn, key) is not None
            for key in ("agent_run_invocation_id", "job_id", "run_id", "move_id")
        ) or any(
            event.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE for event in rows.lifecycle
        ):
            raise ValueError
        return turn
    except Exception:
        raise FunctionToolTurnBindingUnavailable() from None


def bind_consumed_function_tool_turn(
    *,
    connection=None,
    transactions=None,
    scope,
    consent,
    challenge,
    storage,
    expected_history=None,
):
    if connection is not None or transactions is not None or expected_history is None:
        raise FunctionToolTurnBindingUnavailable()
    storage.require_participants(scope)
    storage.history.require_current(expected_history, scope=scope)
    events = storage.events
    turn = require_unbound_function_tool_turn(connection, consent=consent, storage=storage)
    payload = _payload(turn, consent, challenge, previous_revision=turn.revision)
    event = events.append_in_current_transaction(
        scope=scope,
        event_type=FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        actor_id=consent.prepare_result.plan.payload["actor_id"],
        payload=payload,
    )
    transition = dict(
        expected=turn,
        payload=payload,
        event_id=event.id,
        event_sequence=event.sequence,
        timestamp=event.created_at,
    )
    return storage.function_tool_turns.mark_run_bound(scope=scope, **transition)


def read_bound_function_tool_turn(
    *, consent, challenge, storage_provider=None, expected_history=None
):
    """Own an independent live-launch confirmation when no parent owns its read."""
    try:
        if expected_history is None:
            raise FunctionToolTurnBindingUnavailable()
        with (
            storage_provider.phase_session(
                readonly=True, expected_history=expected_history
            ) as owner,
            owner.admitted_read() as (storage, _),
        ):
            return read_bound_function_tool_turn_in_session(
                consent=consent,
                challenge=challenge,
                storage=storage,
            )
    except Exception:
        raise FunctionToolTurnBindingUnavailable() from None


def read_bound_function_tool_turn_in_session(*, consent, challenge, storage):
    """Validate the canonical turn in the initialization owner's coherent read."""
    try:
        storage.require_coherent_read()
        rows = _turn_for_consent(None, consent, storage=storage)
        turn, event = rows.turn, rows.lifecycle[-1]
        if (
            event.event_type != FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
            or event.payload
            != _payload(turn, consent, challenge, previous_revision=turn.revision - 1)
            or turn.move_id is not None
        ):
            raise ValueError
        return turn
    except Exception:
        raise FunctionToolTurnBindingUnavailable() from None


def claimed_consent_facts(
    storage,
    turn_id,
    claimed,
    profile,
    binding,
    memory,
    *,
    execution_facts=None,
):
    """Acquire the current private turn, its input graph and the selected grant rows together."""
    from branespace.app.services.agents.sessions.context.function_tool_context import (
        context_grant_selectors,
    )
    from branespace.app.services.agents.tools.authority.execution_facts import (
        FunctionToolExecutionFacts,
    )
    from branespace.app.services.agents.tools.authority.grants import model_grant_selectors

    store = storage.function_tool_turns
    if type(store).__getattribute__ is not object.__getattribute__:
        return NotImplemented
    reader = vars(type(store)).get("consent_facts")
    if type(reader) is not FunctionType or "consent_facts" in vars(store):
        return NotImplemented
    hinted = vars(type(store)).get("consent_facts_for_claim")
    if (
        claimed is not None
        and type(hinted) is FunctionType
        and "consent_facts_for_claim" not in vars(store)
    ):
        # These keys only prefetch rows. The disclosure boundary independently
        # derives both scopes and checks the current records and their payloads.
        if type(execution_facts) is FunctionToolExecutionFacts:
            selectors = model_grant_selectors(
                execution_facts,
                risk_class=profile.agent.model.provider.risk_class,
            )
        else:
            _, selectors = context_grant_selectors(profile, binding, memory)
        facts = hinted(store, turn_id, caller_session=storage, claimed=claimed, grants=selectors)
        if facts is not NotImplemented:
            return facts
    return reader(store, turn_id, caller_session=storage)


def _turn_for_consent(connection, consent, *, storage):
    plan = consent.prepare_result.plan.payload
    if connection is not None:
        raise ValueError
    if consent.remote is not None:
        consent.remote.require_in_session(storage)
    metadata = plan["request"]["metadata"]["branespace.conversation_turn.v1"]
    store = storage.function_tool_turns
    owner = getattr(consent.conversation_source, "context_owner", None)
    claimed = getattr(owner, "claimed", None)
    facts = claimed_consent_facts(
        storage,
        metadata["turn_id"],
        claimed,
        consent.profile,
        consent.binding,
        consent.memory,
        execution_facts=getattr(consent, "execution_facts", None),
    )
    if facts is NotImplemented:
        rows = store.by_id(metadata["turn_id"])
    elif facts is None:
        rows = None
    elif type(facts) is FunctionToolTurnConsentFacts:
        rows = facts.rows
    else:
        raise ValueError
    if rows is None:
        raise ValueError
    turn = require_function_tool_turn(rows)
    if facts is NotImplemented:
        require_private_turn_in_session(storage, turn)
    elif facts.private_turns != (turn,):
        raise ValueError
    profile, binding = consent.profile.record, consent.binding.payload
    if (
        turn.state is not AgentSessionTurnState.RUNNING
        or turn.execution_profile != binding["execution_profile"]
        or turn.command_origin != plan["command_origin"]
        or turn.web_presenter_session_id
        != (None if consent.remote is not None else plan["presenter_session_id"])
        or turn.selection.preset_id != profile.preset_id
        or turn.selection.preset_revision != profile.revision
        or any(
            getattr(turn.selection, key) != binding[key]
            for key in (
                "agent_provider_id",
                "agent_provider_plugin_id",
                "model_provider_id",
                "model_provider_plugin_id",
                "model_id",
            )
        )
        or metadata
        != {
            "schema_version": 1,
            "turn_id": turn.turn_id,
            "conversation_id": turn.conversation_id,
            "accepted_event_id": turn.accepted_event_id,
            "claimed_generation_id": turn.claimed_generation_id,
            "preset_id": turn.selection.preset_id,
            "preset_revision": turn.selection.preset_revision,
            "conversation_authority_agent_provider_id": turn.conversation_authority_agent_provider_id,
            "conversation_authority_agent_provider_plugin_id": turn.conversation_authority_agent_provider_plugin_id,
        }
    ):
        raise ValueError
    request = AgentRunRequest.from_sequential_payload(
        consent.prepare_result.plan.payload["request"]
    )
    _require_submitted_input(
        connection,
        home=consent.profile.home,
        turn=turn,
        text_blocks=request.text_goals,
        actor=plan["actor_id"],
        storage=storage,
        facts=None if facts is NotImplemented else facts,
    )
    from branespace.app.services.agents.sessions.context.function_tool_context import (
        require_function_tool_turn_context,
    )

    require_function_tool_turn_context(connection, consent=consent, rows=rows, storage=storage)
    return rows


def require_function_tool_initial_input(*, consent, turn, storage):
    """Refresh exact submitted content in the existing initial disclosure read."""
    try:
        storage.require_coherent_read()
        plan = consent.prepare_result.plan.payload
        request = AgentRunRequest.from_sequential_payload(plan["request"])
        facts = claimed_consent_facts(
            storage,
            turn.turn_id,
            turn,
            consent.profile,
            consent.binding,
            consent.memory,
            execution_facts=getattr(consent, "execution_facts", None),
        )
        if facts is not NotImplemented and (
            type(facts) is not FunctionToolTurnConsentFacts or facts.private_turns != (turn,)
        ):
            raise ValueError
        _require_submitted_input(
            None,
            home=consent.profile.home,
            turn=turn,
            text_blocks=request.text_goals,
            actor=plan["actor_id"],
            storage=storage,
            facts=None if facts is NotImplemented else facts,
        )
    except Exception:
        raise FunctionToolTurnBindingUnavailable() from None


def _require_submitted_input(
    connection, *, home, turn, text_blocks, actor="local.node.operator", storage, facts=None
):
    if connection is not None:
        raise ValueError
    events, branes, relations = storage.events, storage.branes, storage.relations
    if facts is not None and (
        type(facts) is not FunctionToolTurnConsentFacts
        or facts.rows.turn != turn
        or len(facts.branes) != 2
        or len(facts.brane_events) != 2
        or len(facts.relations) != 3
        or len(facts.relation_events) != 2
    ):
        raise ValueError
    selectors = (
        (turn.conversation_id, CORE_CONVERSATION_BRANE_TYPE),
        (turn.submitted_message_id, CORE_MESSAGE_BRANE_TYPE),
    )
    if facts is None:
        selected_branes = branes.get_branes(tuple(identity for identity, _ in selectors))
        origins = tuple(item.source_event_id for item in selected_branes if item is not None)
        selected_events = dict(zip(origins, events.get_events(origins), strict=True))
        brane_events = tuple(
            None if item is None else selected_events[item.source_event_id]
            for item in selected_branes
        )
    else:
        selected_branes, brane_events = facts.branes, facts.brane_events
    for (identity, kind), brane, event in zip(
        selectors, selected_branes, brane_events, strict=True
    ):
        if (
            brane is None
            or brane.brane_type != kind
            or event is None
            or event.event_type != BRANE_CREATED_EVENT_TYPE
            or event.source != BRANE_EVENT_SOURCE
            or event.payload != {"brane_id": identity, "brane_type": kind}
            or event.sequence >= turn.accepted_event_sequence
            or kind == CORE_MESSAGE_BRANE_TYPE
            and event.actor_id != actor
        ):
            raise ValueError
    from branespace.kernel.ports.substrate.relations import RelationMatch, RelationTargetWindow

    matches = (
        RelationMatch(
            CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            (
                RelationParticipant(
                    "conversation", RelationTargetType.BRANE, turn.conversation_id, 1
                ),
                RelationParticipant(
                    "message", RelationTargetType.BRANE, turn.submitted_message_id, 2
                ),
            ),
        ),
        RelationMatch(
            CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
            (
                RelationParticipant(
                    "message", RelationTargetType.BRANE, turn.submitted_message_id, 1
                ),
                RelationParticipant(
                    "content", RelationTargetType.OBJECT, turn.submitted_content_object_id, 2
                ),
            ),
        ),
    )
    rows = (
        facts.relations
        if facts is not None
        else relations.read_matches(
            (
                RelationTargetWindow(
                    "brane",
                    turn.submitted_message_id,
                    (CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,),
                    2,
                ),
                *matches,
            )
        )
    )
    if len(rows) != 3 or any(len(group) != 1 for group in rows):
        raise ValueError
    selected = tuple(group[0] for group in rows[1:])
    origins = (
        facts.relation_events
        if facts is not None
        else events.get_events(tuple(item.source_event_id for item in selected))
    )
    for selector, relation, event in zip(matches, selected, origins, strict=True):
        kind, participants = selector.relation_type, selector.participants
        if (
            relation is None
            or relation.weight != 1
            or relation.schema_version != 1
            or event is None
            or event.event_type != RELATION_CREATED_EVENT_TYPE
            or event.source != RELATION_EVENT_SOURCE
            or event.actor_id != actor
            or event.sequence >= turn.accepted_event_sequence
            or event.payload
            != {
                "relation_id": relation.id,
                "relation_type": kind,
                "weight": relation.weight,
                "schema_version": relation.schema_version,
                "participants": relation_participants_payload(participants),
            }
        ):
            raise ValueError
    if text_blocks is None:
        from branespace.app.services.agents.sessions.projections.queries import _read_text_blocks

        blocks, error = _read_text_blocks(
            storage, turn.submitted_message_id, turn.submitted_content_object_id
        )
        if error is not None or not blocks:
            raise ValueError
        expected = message_content_bytes_from_text_blocks(blocks)
        if ObjectId.from_bytes(expected).value != turn.submitted_content_object_id:
            raise ValueError
        return blocks
    expected = message_content_bytes_from_text_blocks(text_blocks)
    content = MessageContentReader(
        storage.structured_content, turn.submitted_message_id
    ).get_bounded(ObjectId(turn.submitted_content_object_id), max_bytes=len(expected))
    if content != expected:
        raise ValueError


def _payload(turn, consent, challenge, *, previous_revision):
    if challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED:
        raise ValueError
    plan = consent.prepare_result.plan.payload
    return validate_function_tool_turn_run_bound(
        {
            "schema_version": 1,
            "turn_id": turn.turn_id,
            "conversation_id": turn.conversation_id,
            "accepted_event_id": turn.accepted_event_id,
            "previous_revision": previous_revision,
            "generation_id": turn.claimed_generation_id,
            "host_generation_id": consent.binding.payload["host_generation_id"],
            "execution_profile": consent.binding.payload["execution_profile"],
            "preset_id": plan["saved_profile_id"],
            "preset_revision": plan["saved_profile_revision"],
            "agent_run_invocation_id": plan["invocation_id"],
            "job_id": challenge.payload["job_id"],
            "run_id": challenge.payload["run_id"],
            "agent_binding_digest": consent.binding.digest,
            "initial_challenge_id": challenge.challenge_id,
            "plan_commitment": consent.prepare_result.plan_commitment,
        }
    )
