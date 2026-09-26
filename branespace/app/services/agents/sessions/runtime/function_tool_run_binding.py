"""Bind the approved conversation turn within initial lifecycle consumption.

This is private application composition, not a separate binding command. The
canonical turn state, exact saved selection and approved request must agree.
"""

from __future__ import annotations

from contextlib import closing

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.delegations.function_tool_turns import (
    function_tool_turn_by_id,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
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


class FunctionToolTurnBindingUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("function_tool_turn_binding_unavailable")


def require_unbound_function_tool_turn(connection, *, consent):
    try:
        rows = _turn_for_consent(connection, consent)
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


def bind_consumed_function_tool_turn(*, connection, transactions, scope, consent, challenge):
    transactions.require_active_for_connection(scope, connection=connection)
    turn = require_unbound_function_tool_turn(connection, consent=consent)
    payload = _payload(turn, consent, challenge, previous_revision=turn.revision)
    event = SQLiteEventStore(connection).append(
        event_type=FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        actor_id=consent.prepare_result.plan.payload["actor_id"],
        payload=payload,
    )
    return SQLiteAgentSessionTurnStore(connection).mark_function_tool_run_bound(
        expected=turn,
        payload=payload,
        event_id=event.id,
        event_sequence=event.sequence,
        timestamp=event.created_at,
    )


def read_bound_function_tool_turn(*, consent, challenge):
    """Strict live-launch readback; cancellation or projection drift never launches."""
    try:
        with (
            closing(connect_readonly_database(database_path(consent.profile.home))) as connection,
            sqlite_read_snapshot(connection),
        ):
            rows = _turn_for_consent(connection, consent)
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


def _turn_for_consent(connection, consent):
    plan = consent.prepare_result.plan.payload
    if consent.remote is not None:
        consent.remote.require_in_connection(connection)
    metadata = plan["request"]["metadata"]["branespace.conversation_turn.v1"]
    rows = function_tool_turn_by_id(connection, turn_id=metadata["turn_id"])
    if rows is None:
        raise ValueError
    turn = require_function_tool_turn(rows)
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
    )
    from branespace.app.services.agents.sessions.context.function_tool_context import (
        require_function_tool_turn_context,
    )

    require_function_tool_turn_context(connection, consent=consent, rows=rows)
    return rows


def _require_submitted_input(connection, *, home, turn, text_blocks, actor="local.node.operator"):
    events, branes, relations = (
        SQLiteEventStore(connection),
        SQLiteBraneStore(connection),
        SQLiteRelationStore(connection),
    )
    for identity, kind in (
        (turn.conversation_id, CORE_CONVERSATION_BRANE_TYPE),
        (turn.submitted_message_id, CORE_MESSAGE_BRANE_TYPE),
    ):
        brane = branes.get_brane(identity)
        event = None if brane is None else events.get_event(brane.source_event_id)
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
    contents = relations.list_relations_for_target_by_types(
        target_type=RelationTargetType.BRANE.value,
        target_id=turn.submitted_message_id,
        relation_types=(CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,),
        limit=2,
    )
    if len(contents) != 1:
        raise ValueError
    for kind, members in (
        (
            CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            (
                ("conversation", RelationTargetType.BRANE, turn.conversation_id),
                ("message", RelationTargetType.BRANE, turn.submitted_message_id),
            ),
        ),
        (
            CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
            (
                ("message", RelationTargetType.BRANE, turn.submitted_message_id),
                ("content", RelationTargetType.OBJECT, turn.submitted_content_object_id),
            ),
        ),
    ):
        participants = tuple(
            RelationParticipant(role=role, target_type=target, target_id=identity, position=index)
            for index, (role, target, identity) in enumerate(members, 1)
        )
        relation = relations.find_relation_by_type_and_participants(
            relation_type=kind, participants=participants
        )
        event = None if relation is None else events.get_event(relation.source_event_id)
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
    expected = message_content_bytes_from_text_blocks(text_blocks)
    content = LocalObjectStore(root=home / "objects").get_bounded(
        ObjectId(turn.submitted_content_object_id), max_bytes=len(expected)
    )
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
