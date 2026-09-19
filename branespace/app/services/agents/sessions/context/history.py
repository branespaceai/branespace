"""Bounded whole-pair history materialization over caller-owned read stores.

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
from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistorySource,
    AgentRunConversationHistorySourceMessage,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionError,
    AgentSessionUnavailable,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.store import (
    CompletedConversationTurnCandidate,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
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

__all__: tuple[str, ...] = ()


def _materialize_bounded_conversation_history(
    *,
    branes: SQLiteBraneStore,
    relations: SQLiteRelationStore,
    objects: LocalObjectStore,
    conversation_id: str,
    candidates: Sequence[CompletedConversationTurnCandidate],
) -> tuple[AgentRunConversationHistorySource, list[Mapping[str, Any]]]:
    if len(candidates) > AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT:
        raise AgentSessionUnavailable("conversation history candidate selection is invalid.")

    bounded_candidates = tuple(candidates[:AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT])
    truncated = len(candidates) > AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT
    selected: list[
        tuple[
            CompletedConversationTurnCandidate,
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
        _require_completed_history_candidate_graph(
            branes=branes,
            relations=relations,
            conversation_id=conversation_id,
            candidate=candidate,
        )
        try:
            submitted_object = ObjectId(candidate.submitted_content_object_id)
            output_object = ObjectId(candidate.output_content_object_id)
            submitted_metadata = objects.inspect_metadata(submitted_object)
            output_metadata = objects.inspect_metadata(output_object)
        except (ValueError, OSError, ObjectNotFoundError, ObjectStoreIntegrityError) as exc:
            raise AgentSessionUnavailable(
                "a selected conversation history object is unavailable."
            ) from exc
        if (
            submitted_metadata.size_bytes > AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT
            or output_metadata.size_bytes > AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT
        ):
            raise AgentSessionUnavailable(
                "a selected conversation history object exceeds its hard limit."
            )
        pair_object_bytes = submitted_metadata.size_bytes + output_metadata.size_bytes
        if (
            aggregate_object_bytes + pair_object_bytes
            > AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT
        ):
            if not selected:
                raise AgentSessionUnavailable(
                    "the newest conversation history pair exceeds the aggregate "
                    "object-byte hard limit."
                )
            truncated = True
            break
        try:
            submitted_content = objects.get_bounded(
                submitted_object,
                max_bytes=submitted_metadata.size_bytes,
            )
            output_content = objects.get_bounded(
                output_object,
                max_bytes=output_metadata.size_bytes,
            )
            if submitted_content is None or output_content is None:
                raise AgentSessionUnavailable(
                    "a selected conversation history object changed during materialization."
                )
            submitted_payload = message_content_payload_from_bytes(submitted_content)
            output_payload = message_content_payload_from_bytes(output_content)
            submitted_blocks = tuple(block["text"] for block in submitted_payload["blocks"])
            output_blocks = tuple(block["text"] for block in output_payload["blocks"])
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
        pair_text_characters = sum(map(len, submitted_blocks + output_blocks))
        if (
            aggregate_text_characters + pair_text_characters
            > AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT
        ):
            if not selected:
                raise AgentSessionUnavailable(
                    "the newest conversation history pair exceeds the decoded-text hard limit."
                )
            truncated = True
            break
        selected.append(
            (
                candidate,
                submitted_blocks,
                output_blocks,
                pair_object_bytes,
                pair_text_characters,
            )
        )
        aggregate_object_bytes += pair_object_bytes
        aggregate_text_characters += pair_text_characters

    if len(selected) < len(bounded_candidates):
        truncated = True

    ordered = tuple(reversed(selected))
    source_messages: list[AgentRunConversationHistorySourceMessage] = []
    selected_pairs: list[Mapping[str, Any]] = []
    for position, (
        candidate,
        submitted_blocks,
        output_blocks,
        pair_object_bytes,
        pair_text_characters,
    ) in enumerate(ordered, start=1):
        source_messages.extend(
            (
                AgentRunConversationHistorySourceMessage(
                    message_id=candidate.submitted_message_id,
                    role="user",
                    text_blocks=submitted_blocks,
                ),
                AgentRunConversationHistorySourceMessage(
                    message_id=candidate.output_message_id,
                    role="assistant",
                    text_blocks=output_blocks,
                ),
            )
        )
        selected_pairs.append(
            {
                "position": position,
                "turn_id": candidate.turn_id,
                "accepted_event_sequence": candidate.accepted_event_sequence,
                "submitted_message_id": candidate.submitted_message_id,
                "submitted_content_object_id": candidate.submitted_content_object_id,
                "output_message_id": candidate.output_message_id,
                "output_content_object_id": candidate.output_content_object_id,
                "pair_object_bytes": pair_object_bytes,
                "pair_text_characters": pair_text_characters,
            }
        )
    return (
        AgentRunConversationHistorySource(
            messages=tuple(source_messages),
            truncated=truncated,
        ),
        selected_pairs,
    )


def _require_completed_history_candidate_graph(
    *,
    branes: SQLiteBraneStore,
    relations: SQLiteRelationStore,
    conversation_id: str,
    candidate: CompletedConversationTurnCandidate,
) -> None:
    conversation = branes.get_brane(conversation_id)
    turn = branes.get_brane(candidate.turn_id)
    submitted = branes.get_brane(candidate.submitted_message_id)
    output = branes.get_brane(candidate.output_message_id)
    if conversation is None or conversation.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        raise AgentSessionUnavailable("conversation history owner is unavailable.")
    if turn is None or turn.brane_type != CORE_CONVERSATION_TURN_BRANE_TYPE:
        raise AgentSessionUnavailable("a conversation history turn is unavailable.")
    if (
        submitted is None
        or submitted.brane_type != CORE_MESSAGE_BRANE_TYPE
        or output is None
        or output.brane_type != CORE_MESSAGE_BRANE_TYPE
    ):
        raise AgentSessionUnavailable("a conversation history message is unavailable.")

    required_relations = (
        (
            CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
            (
                RelationParticipant(
                    role="conversation",
                    target_type=RelationTargetType.BRANE,
                    target_id=conversation_id,
                    position=1,
                ),
                RelationParticipant(
                    role="turn",
                    target_type=RelationTargetType.BRANE,
                    target_id=candidate.turn_id,
                    position=2,
                ),
            ),
        ),
        (
            CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
            (
                RelationParticipant(
                    role="turn",
                    target_type=RelationTargetType.BRANE,
                    target_id=candidate.turn_id,
                    position=1,
                ),
                RelationParticipant(
                    role="message",
                    target_type=RelationTargetType.BRANE,
                    target_id=candidate.submitted_message_id,
                    position=2,
                ),
            ),
        ),
        (
            CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
            (
                RelationParticipant(
                    role="turn",
                    target_type=RelationTargetType.BRANE,
                    target_id=candidate.turn_id,
                    position=1,
                ),
                RelationParticipant(
                    role="message",
                    target_type=RelationTargetType.BRANE,
                    target_id=candidate.output_message_id,
                    position=2,
                ),
            ),
        ),
        (
            CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            (
                RelationParticipant(
                    role="conversation",
                    target_type=RelationTargetType.BRANE,
                    target_id=conversation_id,
                    position=1,
                ),
                RelationParticipant(
                    role="message",
                    target_type=RelationTargetType.BRANE,
                    target_id=candidate.submitted_message_id,
                    position=2,
                ),
            ),
        ),
        (
            CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            (
                RelationParticipant(
                    role="conversation",
                    target_type=RelationTargetType.BRANE,
                    target_id=conversation_id,
                    position=1,
                ),
                RelationParticipant(
                    role="message",
                    target_type=RelationTargetType.BRANE,
                    target_id=candidate.output_message_id,
                    position=2,
                ),
            ),
        ),
        (
            CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
            (
                RelationParticipant(
                    role="message",
                    target_type=RelationTargetType.BRANE,
                    target_id=candidate.submitted_message_id,
                    position=1,
                ),
                RelationParticipant(
                    role="content",
                    target_type=RelationTargetType.OBJECT,
                    target_id=candidate.submitted_content_object_id,
                    position=2,
                ),
            ),
        ),
        (
            CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
            (
                RelationParticipant(
                    role="message",
                    target_type=RelationTargetType.BRANE,
                    target_id=candidate.output_message_id,
                    position=1,
                ),
                RelationParticipant(
                    role="content",
                    target_type=RelationTargetType.OBJECT,
                    target_id=candidate.output_content_object_id,
                    position=2,
                ),
            ),
        ),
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

    _require_single_history_relation_for_targets(
        relations,
        relation_type=CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
        targets=(
            (RelationTargetType.BRANE, candidate.turn_id),
            (RelationTargetType.BRANE, candidate.submitted_message_id),
        ),
    )
    _require_single_history_relation_for_targets(
        relations,
        relation_type=CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
        targets=(
            (RelationTargetType.BRANE, candidate.turn_id),
            (RelationTargetType.BRANE, candidate.output_message_id),
        ),
    )
    _require_single_history_relation_for_targets(
        relations,
        relation_type=CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
        targets=((RelationTargetType.BRANE, candidate.submitted_message_id),),
    )
    _require_single_history_relation_for_targets(
        relations,
        relation_type=CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
        targets=((RelationTargetType.BRANE, candidate.output_message_id),),
    )


def _require_single_history_relation_for_targets(
    relations: SQLiteRelationStore,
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
