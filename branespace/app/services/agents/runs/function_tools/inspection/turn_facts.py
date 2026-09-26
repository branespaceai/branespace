"""Non-authorizing checks for canonical turn state and exact Run correlation."""

from __future__ import annotations

import re
from dataclasses import asdict

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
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
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
    validate_function_tool_turn_run_bound,
)


def require_function_tool_turn(rows, *, root=None, last_move=None):
    turn, events = rows.turn, rows.lifecycle
    first, last = events[0], events[-1]
    actor = "local.node.operator"
    if turn.command_origin == "remote.channel":
        if (
            type(first.actor_id) is not str
            or re.fullmatch(r"remote\.channel:[0-9a-f]{64}", first.actor_id) is None
        ):
            raise ValueError("function_tool_remote_turn_actor_invalid")
        actor = first.actor_id
    actors = {actor, turn.selection.agent_provider_plugin_id}
    if turn.command_origin == "remote.channel":
        actors.add("local.node.operator")  # The local operator may cancel or recover this turn.
    if (
        rows.brane.id != turn.turn_id
        or rows.brane.brane_type != CORE_CONVERSATION_TURN_BRANE_TYPE
        or rows.brane_event.id != rows.brane.source_event_id
        or rows.brane_event.event_type != BRANE_CREATED_EVENT_TYPE
        or rows.brane_event.source != BRANE_EVENT_SOURCE
        or rows.brane_event.actor_id != actor
        or rows.brane_event.payload
        != {"brane_id": turn.turn_id, "brane_type": CORE_CONVERSATION_TURN_BRANE_TYPE}
        or rows.brane_event.sequence >= first.sequence
        or first.event_type != AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE
        or first.actor_id != actor
        or (first.id, first.sequence) != (turn.accepted_event_id, turn.accepted_event_sequence)
        or (last.id, last.sequence) != (turn.latest_event_id, turn.latest_event_sequence)
        or turn.revision != len(events)
        or first.payload != _accepted(turn)
    ):
        raise ValueError("function_tool_turn_root_invalid")
    state = AgentSessionTurnState.QUEUED
    generation = bound = None
    terminal_types = {
        AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE: AgentSessionTurnState.COMPLETED,
        AGENT_SESSION_TURN_FAILED_EVENT_TYPE: AgentSessionTurnState.FAILED,
        AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE: AgentSessionTurnState.CANCELLED,
        AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE: AgentSessionTurnState.OUTCOME_UNKNOWN,
    }
    for ordinal, event in enumerate(events, 1):
        value = event.payload
        if (
            event.source != AGENT_SESSION_TURN_EVENT_SOURCE
            or event.actor_id not in actors
            or type(value.get("schema_version")) is not int
            or value["schema_version"] != 1
            or value.get("turn_id") != turn.turn_id
            or value.get("conversation_id") != turn.conversation_id
            or ordinal > 1
            and (
                event.sequence <= events[ordinal - 2].sequence
                or type(value.get("previous_revision")) is not int
                or value["previous_revision"] != ordinal - 1
            )
        ):
            raise ValueError("function_tool_turn_lifecycle_invalid")
        if ordinal == 1:
            continue
        if event.event_type == AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE:
            if state is not AgentSessionTurnState.QUEUED:
                raise ValueError
            state, generation = AgentSessionTurnState.RUNNING, value.get("generation_id")
        elif event.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE:
            if state is not AgentSessionTurnState.RUNNING or bound is not None:
                raise ValueError
            _require_binding(rows, event=event, generation=generation)
            bound = event
        elif event.event_type == AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE:
            if (
                state is not AgentSessionTurnState.RUNNING
                or value.get("generation_id") != generation
            ):
                raise ValueError
            state = AgentSessionTurnState.CANCELLATION_REQUESTED
        elif event.event_type in terminal_types:
            new = terminal_types[event.event_type]
            if not (
                state is AgentSessionTurnState.RUNNING
                or state is AgentSessionTurnState.CANCELLATION_REQUESTED
                and new is not AgentSessionTurnState.COMPLETED
                or state is AgentSessionTurnState.QUEUED
                and new is AgentSessionTurnState.CANCELLED
            ):
                raise ValueError
            state = new
        else:
            raise ValueError
    if state is not turn.state or generation != turn.claimed_generation_id:
        raise ValueError("function_tool_turn_projection_invalid")
    if bound is None and (
        rows.challenge is not None
        or turn.state
        in {AgentSessionTurnState.RUNNING, AgentSessionTurnState.CANCELLATION_REQUESTED}
        and any(
            getattr(turn, key) is not None
            for key in ("job_id", "run_id", "agent_run_invocation_id")
        )
    ):
        raise ValueError("function_tool_turn_binding_missing")
    _require_relations(rows, actors=actors)
    if root is not None:
        _require_run(rows, root=root, last_move=last_move, bound=bound)
    return turn


def function_tool_run_turn_summary(rows, *, root, tail, classification):
    """A terminal turn can establish uncertainty; an open dispatch alone cannot."""
    turn = (
        None
        if rows is None
        else require_function_tool_turn(
            rows, root=root, last_move=None if tail is None else tail.move
        )
    )
    quarantined = None
    if turn is not None:
        known = {
            AgentSessionTurnState.COMPLETED: "completed",
            AgentSessionTurnState.FAILED: "failed",
            AgentSessionTurnState.CANCELLED: "cancelled",
        }
        late_cancellation = (
            turn.state is AgentSessionTurnState.CANCELLED
            and classification in {"completed", "failed"}
            and any(
                event.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
                for event in rows.lifecycle
            )
        )
        withheld_response = (
            turn.state is AgentSessionTurnState.FAILED
            and turn.reason_code == "function_tool_response_withheld"
            and classification == "completed"
            and rows.challenge is not None
            and rows.challenge.state.value == "consumed"
        )
        if (
            turn.state in known
            and classification != known[turn.state]
            and not (late_cancellation or withheld_response)
        ):
            raise ValueError("function_tool_turn_terminal_state_mismatch")
        if turn.state is AgentSessionTurnState.OUTCOME_UNKNOWN and classification == "running":
            classification = "outcome_unknown"
            if (
                tail is None
                or tail.tool is None
                or tail.tool.dispatch_event_id is None
                or tail.tool.settlement_event_id is not None
            ):
                if not any(
                    event.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
                    for event in rows.lifecycle
                ):
                    raise ValueError("function_tool_turn_unresolved_dispatch_missing")
            else:
                dispatch = next(
                    event
                    for event in root.invocation_events
                    if event.id == tail.tool.dispatch_event_id
                )
                if dispatch.sequence >= rows.lifecycle[-1].sequence:
                    raise ValueError("function_tool_turn_uncertainty_precedes_dispatch")
                quarantined = {
                    "scope": "run",
                    "run_id": root.run.id,
                    "move_id": tail.move.id,
                    "binding_digest": tail.tool.reservation.approval.payload[
                        "saved_profile_tool_binding_digest"
                    ],
                    "connection_binding_digest": tail.tool.reservation.approval.payload[
                        "connection_binding_digest"
                    ],
                }
    return classification, {
        "turn_id": None if turn is None else turn.turn_id,
        "session_id": None if turn is None else turn.conversation_id,
        "turn_state": None if turn is None else turn.state.value,
        "turn_terminal_event_id": None
        if turn is None
        or turn.state
        not in {
            AgentSessionTurnState.COMPLETED,
            AgentSessionTurnState.FAILED,
            AgentSessionTurnState.CANCELLED,
            AgentSessionTurnState.OUTCOME_UNKNOWN,
        }
        else turn.latest_event_id,
        "quarantined_resource": quarantined,
    }


def _accepted(turn):
    selection = turn.selection
    return {
        "schema_version": 1,
        "turn_id": turn.turn_id,
        "conversation_id": turn.conversation_id,
        "submitted_message_id": turn.submitted_message_id,
        "submitted_content_object_id": turn.submitted_content_object_id,
        "execution_profile": turn.execution_profile,
        "preset_id": selection.preset_id,
        "preset_revision": selection.preset_revision,
        "agent_provider_id": selection.agent_provider_id,
        "agent_provider_plugin_id": selection.agent_provider_plugin_id,
        "conversation_authority_agent_provider_id": turn.conversation_authority_agent_provider_id,
        "conversation_authority_agent_provider_plugin_id": turn.conversation_authority_agent_provider_plugin_id,
        "web_presenter_session_id": turn.web_presenter_session_id,
        "model_provider_id": selection.model_provider_id,
        "model_provider_plugin_id": selection.model_provider_plugin_id,
        "model_id": selection.model_id,
        "attachments": [asdict(item) for item in turn.attachments],
        "attachment_egress_confirmed": turn.attachment_egress_confirmed,
        "command_origin": turn.command_origin,
    }


def _require_relations(rows, *, actors):
    turn = rows.turn
    expected = {
        CORE_CONVERSATION_HAS_TURN_RELATION_TYPE: (
            _participant("conversation", "brane", turn.conversation_id, 1),
            _participant("turn", "brane", turn.turn_id, 2),
        ),
        CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE: (
            _participant("turn", "brane", turn.turn_id, 1),
            _participant("message", "brane", turn.submitted_message_id, 2),
        ),
    }
    if all(value is not None for value in (turn.job_id, turn.run_id, turn.move_id)):
        expected[CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE] = (
            _participant("turn", "brane", turn.turn_id, 1),
            _participant("job", "job", turn.job_id, 2),
            _participant("run", "run", turn.run_id, 3),
            _participant("move", "move", turn.move_id, 4),
        )
    if turn.state is AgentSessionTurnState.COMPLETED:
        expected[CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE] = (
            _participant("turn", "brane", turn.turn_id, 1),
            _participant("message", "brane", turn.output_message_id, 2),
        )
    if len(rows.relations) != len(expected):
        raise ValueError("function_tool_turn_relations_invalid")
    seen = set()
    for relation, event in zip(rows.relations, rows.relation_events, strict=True):
        if (
            relation.relation_type in seen
            or relation.relation_type not in expected
            or relation.participants != expected[relation.relation_type]
            or relation.weight != 1.0
            or relation.schema_version != 1
            or event.event_type != RELATION_CREATED_EVENT_TYPE
            or event.source != RELATION_EVENT_SOURCE
            or event.id != relation.source_event_id
            or event.actor_id not in actors
            or event.sequence <= rows.brane_event.sequence
            or event.sequence >= turn.latest_event_sequence
            or event.payload
            != {
                "relation_id": relation.id,
                "relation_type": relation.relation_type,
                "weight": relation.weight,
                "schema_version": relation.schema_version,
                "participants": relation_participants_payload(relation.participants),
            }
        ):
            raise ValueError("function_tool_turn_relation_lineage_invalid")
        seen.add(relation.relation_type)


def _require_run(rows, *, root, last_move, bound):
    turn, metadata = rows.turn, root.job.payload
    binding = metadata["binding"]
    if (
        turn.execution_profile != metadata["execution_profile"]
        or turn.command_origin != metadata["initiator"]["command_origin"]
        or (turn.job_id, turn.run_id, turn.agent_run_invocation_id)
        != (root.job.id, root.run.id, metadata["invocation_id"])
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
        or len(rows.lifecycle) < 2
        or rows.lifecycle[1].event_type != AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE
        or rows.lifecycle[1].sequence >= root.root_events[0].sequence
        or turn.move_id is not None
        and (last_move is None or turn.move_id != last_move.id)
    ):
        raise ValueError("function_tool_turn_run_mismatch")
    if bound is not None:
        value, challenge = bound.payload, rows.challenge.payload
        if (
            bound.sequence <= root.root_events[-1].sequence
            or value["agent_binding_digest"] != metadata["binding_digest"]
            or value["host_generation_id"] != binding["host_generation_id"]
            or value["plan_commitment"] != metadata["plan_commitment"]
            or challenge["delegation_id"] != root.delegation.delegation_id
            or any(
                challenge[key] != binding[key]
                for key in (
                    "agent_provider_id",
                    "agent_provider_plugin_id",
                    "model_provider_id",
                    "model_provider_plugin_id",
                    "model_id",
                )
            )
        ):
            raise ValueError("function_tool_turn_binding_run_mismatch")
        if turn.state in {
            AgentSessionTurnState.RUNNING,
            AgentSessionTurnState.CANCELLATION_REQUESTED,
        }:
            if turn.move_id is not None:
                raise ValueError
            return
    elif last_move is None or turn.move_id != last_move.id:
        raise ValueError("function_tool_turn_run_mismatch")
    terminal = rows.lifecycle[-1]
    if terminal.payload.get("reason_code") == "process_generation_lost":
        if (
            turn.state is not AgentSessionTurnState.OUTCOME_UNKNOWN
            or terminal.payload.get("previous_generation_id") != turn.claimed_generation_id
        ):
            raise ValueError
    elif (
        turn.move_id != (None if last_move is None else last_move.id)
        and not (
            # Lost readback may withhold the tail selector; the early binding
            # still proves the Run, whose actual Move prefix is inspected above.
            bound is not None
            and turn.state is AgentSessionTurnState.OUTCOME_UNKNOWN
            and turn.move_id is None
        )
    ) or any(
        terminal.payload.get(key) != getattr(turn, key)
        for key in ("job_id", "run_id", "agent_run_invocation_id", "move_id")
    ):
        raise ValueError("function_tool_turn_terminal_provenance_invalid")
    if turn.state is AgentSessionTurnState.COMPLETED and any(
        terminal.payload.get(key) != getattr(turn, key)
        for key in ("output_message_id", "output_content_object_id")
    ):
        raise ValueError


def _require_binding(rows, *, event, generation):
    turn, challenge = rows.turn, rows.challenge
    value = validate_function_tool_turn_run_bound(event.payload)
    if (
        event.actor_id != rows.lifecycle[0].actor_id
        or challenge is None
        or challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
        or any(
            value[key] != getattr(turn, key)
            for key in (
                "turn_id",
                "conversation_id",
                "accepted_event_id",
                "execution_profile",
                "job_id",
                "run_id",
                "agent_run_invocation_id",
            )
        )
        or value["generation_id"] != generation
        or value["preset_id"] != turn.selection.preset_id
        or value["preset_revision"] != turn.selection.preset_revision
        or value["initial_challenge_id"] != challenge.challenge_id
        or value["agent_run_invocation_id"] != challenge.payload["invocation_id"]
        or any(
            value[key] != challenge.payload[key]
            for key in (
                "job_id",
                "run_id",
                "agent_binding_digest",
                "host_generation_id",
                "execution_profile",
                "plan_commitment",
            )
        )
        or challenge.payload["actor_id"] != rows.lifecycle[0].actor_id
        or challenge.payload["command_origin"] != turn.command_origin
    ):
        raise ValueError("function_tool_turn_binding_invalid")


def _participant(role, target_type, target_id, position):
    return RelationParticipant(
        role=role,
        target_type=RelationTargetType(target_type),
        target_id=target_id,
        position=position,
    )
