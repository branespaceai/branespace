"""Bounded whole-turn history materialization over caller-owned read stores.

The caller owns current authority, candidate acquisition, and the surrounding
transaction. This module validates graph and object evidence without recording
selection events or changing turn state.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistorySource,
    AgentRunConversationHistorySourceMessage,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionError,
    AgentSessionUnavailable,
)
from branespace.kernel.domain.agents.sessions.history import (
    ConversationHistoryTurnCandidate,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT,
    AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
    AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT,
    AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT,
    AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT,
    AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT,
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    AgentSessionTurnState,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.message_content import (
    MessageContentValidationError,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)
from branespace.kernel.ports.substrate.branes import BraneStore
from branespace.kernel.ports.substrate.objects import StructuredContentStore
from branespace.kernel.ports.substrate.relations import RelationStore

__all__: tuple[str, ...] = ()


def _materialize_bounded_conversation_history(
    *,
    branes: BraneStore,
    relations: RelationStore,
    objects: StructuredContentStore,
    conversation_id: str,
    candidates: Sequence[ConversationHistoryTurnCandidate],
) -> tuple[AgentRunConversationHistorySource, list[Mapping[str, Any]]]:
    if len(candidates) > AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT:
        raise AgentSessionUnavailable("conversation history candidate selection is invalid.")

    bounded_candidates = tuple(candidates[:AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT])
    truncated = len(candidates) > AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT
    selected: list[
        tuple[
            ConversationHistoryTurnCandidate,
            tuple[str, ...],
            tuple[str, ...],
            int,
            int,
        ]
    ] = []
    aggregate_object_bytes = 0
    aggregate_text_characters = 0

    for candidate in bounded_candidates:
        if len(selected) >= AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT:
            truncated = True
            break
        _require_history_candidate_graph(
            branes=branes,
            relations=relations,
            conversation_id=conversation_id,
            candidate=candidate,
        )
        message_ids = [candidate.submitted_message_id]
        object_ids = [candidate.submitted_content_object_id]
        if candidate.output_content_object_id is not None:
            object_ids.append(candidate.output_content_object_id)
            message_ids.append(candidate.output_message_id)
        try:
            selected_objects = tuple(ObjectId(value) for value in object_ids)
            readers = tuple(MessageContentReader(objects, identity) for identity in message_ids)
            metadata = tuple(
                reader.inspect_metadata(value)
                for reader, value in zip(readers, selected_objects, strict=True)
            )
        except (ValueError, OSError, ObjectNotFoundError, ObjectStoreIntegrityError) as exc:
            raise AgentSessionUnavailable(
                "a selected conversation history object is unavailable."
            ) from exc
        if any(
            item.size_bytes > AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT for item in metadata
        ):
            raise AgentSessionUnavailable(
                "a selected conversation history object exceeds its hard limit."
            )
        turn_object_bytes = sum(item.size_bytes for item in metadata)
        if (
            aggregate_object_bytes + turn_object_bytes
            > AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT
        ):
            if not selected:
                raise AgentSessionUnavailable(
                    "the newest conversation history turn exceeds the aggregate object-byte hard limit."
                )
            truncated = True
            break
        try:
            messages = []
            for reader, object_id, item in zip(readers, selected_objects, metadata, strict=True):
                content = reader.get_bounded(object_id, max_bytes=item.size_bytes)
                if content is None:
                    raise AgentSessionUnavailable(
                        "a selected conversation history object changed during materialization."
                    )
                payload = message_content_payload_from_bytes(content)
                messages.append(tuple(block["text"] for block in payload["blocks"]))
            submitted_blocks = messages[0]
            output_blocks = messages[1] if len(messages) == 2 else ()
        except AgentSessionError:
            raise
        except (
            OSError,
            ObjectNotFoundError,
            ObjectStoreIntegrityError,
            MessageContentValidationError,
        ) as exc:
            raise AgentSessionUnavailable(
                "a selected conversation history message is malformed."
            ) from exc
        turn_text_characters = sum(map(len, submitted_blocks + output_blocks))
        if (
            aggregate_text_characters + turn_text_characters
            > AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT
        ):
            if not selected:
                raise AgentSessionUnavailable(
                    "the newest conversation history turn exceeds the decoded-text hard limit."
                )
            truncated = True
            break
        selected.append(
            (
                candidate,
                submitted_blocks,
                output_blocks,
                turn_object_bytes,
                turn_text_characters,
            )
        )
        aggregate_object_bytes += turn_object_bytes
        aggregate_text_characters += turn_text_characters

    if len(selected) < len(bounded_candidates):
        truncated = True

    ordered = tuple(reversed(selected))
    source_messages: list[AgentRunConversationHistorySourceMessage] = []
    selected_turns: list[Mapping[str, Any]] = []
    for position, (
        candidate,
        submitted_blocks,
        output_blocks,
        turn_object_bytes,
        turn_text_characters,
    ) in enumerate(ordered, start=1):
        source_messages.append(
            AgentRunConversationHistorySourceMessage(
                message_id=candidate.submitted_message_id,
                role="user",
                text_blocks=submitted_blocks,
            )
        )
        if candidate.output_message_id is not None:
            source_messages.append(
                AgentRunConversationHistorySourceMessage(
                    message_id=candidate.output_message_id,
                    role="assistant",
                    text_blocks=output_blocks,
                )
            )
        selected_turns.append(
            {
                "position": position,
                "turn_id": candidate.turn_id,
                "accepted_event_sequence": candidate.accepted_event_sequence,
                "state": candidate.state.value,
                "submitted_message_id": candidate.submitted_message_id,
                "submitted_content_object_id": candidate.submitted_content_object_id,
                "output_message_id": candidate.output_message_id,
                "output_content_object_id": candidate.output_content_object_id,
                "turn_object_bytes": turn_object_bytes,
                "turn_text_characters": turn_text_characters,
            }
        )
    return (
        AgentRunConversationHistorySource(
            messages=tuple(source_messages),
            truncated=truncated,
        ),
        selected_turns,
    )


def _require_history_candidate_graph(
    *,
    branes: BraneStore,
    relations: RelationStore,
    conversation_id: str,
    candidate: ConversationHistoryTurnCandidate,
) -> None:
    completed = candidate.state is AgentSessionTurnState.COMPLETED
    if candidate.state not in {
        AgentSessionTurnState.COMPLETED,
        AgentSessionTurnState.FAILED,
        AgentSessionTurnState.CANCELLED,
    } or (
        completed
        and (candidate.output_message_id is None or candidate.output_content_object_id is None)
    ):
        raise AgentSessionUnavailable("conversation history candidate state is invalid.")
    if not completed and (
        candidate.output_message_id is not None or candidate.output_content_object_id is not None
    ):
        raise AgentSessionUnavailable("unfinished assistant context is forbidden.")
    _require_turn_content_graph(
        branes=branes, relations=relations, conversation_id=conversation_id, candidate=candidate
    )


def _require_turn_content_graph(*, branes, relations, conversation_id, candidate):
    """Prove text graph custody for an exact, already validated turn record."""
    completed = candidate.state is AgentSessionTurnState.COMPLETED
    if completed != (candidate.output_message_id is not None):
        raise AgentSessionUnavailable("Turn output graph does not match its canonical state.")
    if (candidate.output_message_id is None) != (candidate.output_content_object_id is None):
        raise AgentSessionUnavailable("Turn output graph is incomplete.")
    conversation = branes.get_brane(conversation_id)
    turn = branes.get_brane(candidate.turn_id)
    if conversation is None or conversation.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        raise AgentSessionUnavailable("conversation history owner is unavailable.")
    if turn is None or turn.brane_type != CORE_CONVERSATION_TURN_BRANE_TYPE:
        raise AgentSessionUnavailable("a conversation history turn is unavailable.")
    required_relations = [
        (
            CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
            (
                _participant("conversation", conversation_id, 1),
                _participant("turn", candidate.turn_id, 2),
            ),
        )
    ]
    messages = [
        (
            candidate.submitted_message_id,
            candidate.submitted_content_object_id,
            CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
        )
    ]
    if completed:
        messages.append(
            (
                candidate.output_message_id,
                candidate.output_content_object_id,
                CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
            )
        )
    elif relations.list_relations_for_target_by_types(
        target_type=RelationTargetType.BRANE.value,
        target_id=candidate.turn_id,
        relation_types=(CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,),
        limit=1,
    ):
        raise AgentSessionUnavailable("unfinished conversation history has generated output.")
    for message_id, object_id, role_relation in messages:
        message = branes.get_brane(message_id)
        if message is None or message.brane_type != CORE_MESSAGE_BRANE_TYPE:
            raise AgentSessionUnavailable("a conversation history message is unavailable.")
        required_relations.extend(
            (
                (
                    role_relation,
                    (
                        _participant("turn", candidate.turn_id, 1),
                        _participant("message", message_id, 2),
                    ),
                ),
                (
                    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
                    (
                        _participant("conversation", conversation_id, 1),
                        _participant("message", message_id, 2),
                    ),
                ),
                (
                    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
                    (
                        _participant("message", message_id, 1),
                        RelationParticipant(
                            role="content",
                            target_type=RelationTargetType.OBJECT,
                            target_id=object_id,
                            position=2,
                        ),
                    ),
                ),
            )
        )
        _require_single_history_relation_for_targets(
            relations,
            relation_type=role_relation,
            targets=(
                (RelationTargetType.BRANE, candidate.turn_id),
                (RelationTargetType.BRANE, message_id),
            ),
        )
        _require_single_history_relation_for_targets(
            relations,
            relation_type=CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
            targets=((RelationTargetType.BRANE, message_id),),
        )
    if any(
        relations.find_relation_by_type_and_participants(
            relation_type=relation_type,
            participants=participants,
        )
        is None
        for relation_type, participants in required_relations
    ):
        raise AgentSessionUnavailable("a conversation history graph is incomplete.")


def _participant(role: str, target_id: str, position: int) -> RelationParticipant:
    return RelationParticipant(
        role=role, target_type=RelationTargetType.BRANE, target_id=target_id, position=position
    )


def _require_single_history_relation_for_targets(
    relations: RelationStore,
    *,
    relation_type: str,
    targets: tuple[tuple[RelationTargetType, str], ...],
) -> None:
    for target_type, target_id in targets:
        matching = relations.list_relations_for_target_by_types(
            target_type=target_type.value,
            target_id=target_id,
            relation_types=(relation_type,),
            limit=2,
        )
        if len(matching) != 1:
            raise AgentSessionUnavailable("a conversation history graph has competing relations.")
