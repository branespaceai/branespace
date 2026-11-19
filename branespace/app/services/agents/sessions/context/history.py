"""Complete eligible history materialization over caller-owned read stores.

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
from branespace.app.services.agents.conversations.messages.content import (
    MessageContentDecode,
    MessageContentReader,
    message_content_batch,
)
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
from branespace.kernel.domain.agents.sessions.history_contracts import (
    CONVERSATION_HISTORY_PAGE_SIZE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    AgentSessionTurnState,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.message_content import (
    MessageContentValidationError,
)
from branespace.kernel.domain.substrate.objects import (
    MAX_CONTENT_BATCH_ITEM_BYTES,
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)
from branespace.kernel.ports.substrate.branes import BraneStore
from branespace.kernel.ports.substrate.objects import StructuredContentStore
from branespace.kernel.ports.substrate.relations import (
    RelationMatch,
    RelationStore,
    RelationTargetWindow,
)

__all__: tuple[str, ...] = ()


def _read_history_content(reader, object_id):
    """Read small exact bodies once; preserve full coverage for larger bodies.

    The content port verifies both the reference and stored size/hash on read.
    Metadata is needed only to bound a body beyond the small initial probe.
    """
    content = reader.get_bounded(object_id, max_bytes=MAX_CONTENT_BATCH_ITEM_BYTES)
    if content is not None:
        if len(content) > MAX_CONTENT_BATCH_ITEM_BYTES:
            raise ObjectStoreIntegrityError("Conversation history read exceeded its bound.")
        return content
    metadata = reader.inspect_metadata(object_id)
    content = reader.get_bounded(object_id, max_bytes=metadata.size_bytes)
    if content is None or len(content) != metadata.size_bytes:
        raise AgentSessionUnavailable(
            "a selected conversation history object changed during materialization."
        )
    return content


def observed_history_bodies(session, observations, conversation_id, selectors, *, refresh=False):
    """Borrow message bytes only from the original protected content store in this prompt."""
    from sys import modules

    from branespace.data_layer.transactions.canonical_commands import (
        command_implementations_current,
    )

    if (observations is None or observations._closed or not selectors or len(selectors) > 512
            or _read_history_content is not _ORIGINAL_HISTORY_READ
            or MessageContentReader.get_bounded is not _ORIGINAL_READER):
        return None
    store = session.structured_content
    cls = type(store)
    if cls.__module__ not in _CONTENT_MODULES:
        return None
    module = modules[cls.__module__]
    if (getattr(module, _CONTENT_MODULES[cls.__module__], None) is not cls
            or getattr(store, "_connection", None) is not session._connection
            or not command_implementations_current(module._PROMPT_CONTENT_IMPLEMENTATIONS, participants=(store,))):
        return None

    def read():
        decoded = MessageContentDecode()
        values = {}
        total = 0
        unique = tuple(dict.fromkeys(selectors))
        with message_content_batch(store, unique) as content_store:
            for identity, revision in unique:
                raw = _read_history_content(MessageContentReader(content_store, identity), ObjectId(revision))
                total += len(raw)
                if total > 8 * 1024 * 1024:
                    return None
                values[identity, revision] = (len(raw), *decoded.summary(raw))
        return values

    return observations.history_bodies(session, conversation_id, selectors, read, refresh=refresh)


_ORIGINAL_HISTORY_READ = _read_history_content
_ORIGINAL_READER = MessageContentReader.get_bounded
_CONTENT_MODULES = {
    "branespace.data_layer." + engine + ".substrate.content" + (".store" if engine == "sqlite" else ""):
        name + "StructuredContentStore"
    for engine, name in (("sqlite", "SQLite"), ("postgresql", "PostgreSQL"), ("mysql", "MySQL"),
                         ("sqlserver", "SQLServer"), ("oracle", "Oracle"))
}


def iter_history_before(read_page, *, conversation_id, before_sequence, **scope):
    """Read every eligible earlier turn in bounded, strictly advancing pages."""
    cursor = before_sequence
    while True:
        page = read_page(
            conversation_id=conversation_id,
            before_sequence=cursor,
            limit=CONVERSATION_HISTORY_PAGE_SIZE,
            **scope,
        )
        if not page:
            return
        for record in page:
            if cursor is not None and record.accepted_event_sequence >= cursor:
                raise AgentSessionUnavailable("conversation history cursor did not advance.")
            cursor = record.accepted_event_sequence
            yield record


def _materialize_bounded_conversation_history(
    *,
    branes: BraneStore,
    relations: RelationStore,
    objects: StructuredContentStore,
    conversation_id: str,
    candidates: Sequence[ConversationHistoryTurnCandidate],
    defer_bodies: bool = False,
    storage=None, observations=None,
) -> tuple[AgentRunConversationHistorySource, list[Mapping[str, Any]]]:
    selected: list[
        tuple[
            ConversationHistoryTurnCandidate,
            tuple[AgentRunConversationHistorySourceMessage, ...],
            int,
            int,
        ]
    ] = []

    _require_history_candidate_graphs(
        branes=branes,
        relations=relations,
        conversation_id=conversation_id,
        candidates=candidates,
    )
    selectors = tuple(
        (message, value)
        for candidate in candidates
        for message, value in (
            (candidate.submitted_message_id, candidate.submitted_content_object_id),
            (candidate.output_message_id, candidate.output_content_object_id),
        )
        if message is not None
    )
    verified = (None if storage is None or storage.structured_content is not objects else
                observed_history_bodies(storage, observations, conversation_id, selectors))
    with message_content_batch(objects, selectors) as content_store:
        decoded = MessageContentDecode()
        for candidate in candidates:
            message_ids = [candidate.submitted_message_id]
            object_ids = [candidate.submitted_content_object_id]
            if candidate.output_content_object_id is not None:
                object_ids.append(candidate.output_content_object_id)
                message_ids.append(candidate.output_message_id)
            try:
                selected_objects = tuple(ObjectId(value) for value in object_ids)
                readers = tuple(
                    MessageContentReader(content_store, identity) for identity in message_ids
                )
            except (ValueError, OSError, ObjectNotFoundError, ObjectStoreIntegrityError) as exc:
                raise AgentSessionUnavailable(
                    "a selected conversation history object is unavailable."
                ) from exc
            try:
                messages, turn_text_characters, turn_object_bytes = [], 0, 0
                for index, (reader, object_id) in enumerate(
                    zip(readers, selected_objects, strict=True)
                ):
                    if verified is None:
                        content = _read_history_content(reader, object_id)
                        size, (blocks, text_metadata, characters) = len(content), decoded.summary(content)
                        del content
                    else:
                        size, blocks, text_metadata, characters = verified[message_ids[index], str(object_id)]
                    turn_object_bytes += size
                    turn_text_characters += characters
                    messages.append(
                        AgentRunConversationHistorySourceMessage(
                            message_id=message_ids[index],
                            role="user" if index == 0 else "assistant",
                            text_blocks=() if defer_bodies else blocks,
                            content_object_id=str(object_id),
                            text_metadata=text_metadata if defer_bodies else None,
                        )
                    )
                    # The next source may be large; do not retain its predecessor.
                    del blocks, text_metadata
            except AgentSessionError:
                raise
            except (
                ValueError,
                OSError,
                ObjectNotFoundError,
                ObjectStoreIntegrityError,
                MessageContentValidationError,
            ) as exc:
                raise AgentSessionUnavailable(
                    "a selected conversation history message is malformed."
                ) from exc
            selected.append(
                (
                    candidate,
                    tuple(messages),
                    turn_object_bytes,
                    turn_text_characters,
                )
            )
    ordered = tuple(reversed(selected))
    source_messages: list[AgentRunConversationHistorySourceMessage] = []
    selected_turns: list[Mapping[str, Any]] = []
    for position, (
        candidate,
        messages,
        turn_object_bytes,
        turn_text_characters,
    ) in enumerate(ordered, start=1):
        source_messages.extend(messages)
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
            truncated=False,
        ),
        selected_turns,
    )


def _require_history_candidate_graph(*, branes, relations, conversation_id, candidate):
    return _require_history_candidate_graphs(
        branes=branes,
        relations=relations,
        conversation_id=conversation_id,
        candidates=(candidate,),
    )


def _require_history_candidate_graphs(*, branes, relations, conversation_id, candidates):
    for candidate in candidates:
        _require_history_candidate_state(candidate)
    _require_history_graphs(branes, relations, conversation_id, candidates)


def _require_history_candidate_state(candidate):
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


def _require_turn_content_graph(*, branes, relations, conversation_id, candidate):
    _require_history_graphs(branes, relations, conversation_id, (candidate,))


def _history_graph_selectors(conversation_id, candidate):
    """Exact required projections and relations; this creates no authority."""
    completed = candidate.state is AgentSessionTurnState.COMPLETED
    if completed != (candidate.output_message_id is not None):
        raise AgentSessionUnavailable("Turn output graph does not match its canonical state.")
    if (candidate.output_message_id is None) != (candidate.output_content_object_id is None):
        raise AgentSessionUnavailable("Turn output graph is incomplete.")
    required_branes = [
        (conversation_id, CORE_CONVERSATION_BRANE_TYPE),
        (candidate.turn_id, CORE_CONVERSATION_TURN_BRANE_TYPE),
    ]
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
    windows = []
    if not completed:
        windows.append(
            (
                RelationTargetWindow(
                    "brane",
                    candidate.turn_id,
                    (CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,),
                    1,
                ),
                0,
            )
        )
    for message_id, object_id, role_relation in messages:
        required_branes.append((message_id, CORE_MESSAGE_BRANE_TYPE))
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
        windows.extend(
            (RelationTargetWindow(target.value, identity, (kind,), 2), 1)
            for kind, targets in (
                (
                    role_relation,
                    (
                        (RelationTargetType.BRANE, candidate.turn_id),
                        (RelationTargetType.BRANE, message_id),
                    ),
                ),
                (
                    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
                    ((RelationTargetType.BRANE, message_id),),
                ),
            )
            for target, identity in targets
        )
    selectors = [window for window, _ in windows]
    expected = [(count, "window", None) for _, count in windows]
    # A uniqueness window already returns the complete relation. When it has
    # exactly one row, check its participants directly instead of querying the
    # same relation a second time. Both checks share this one acquisition; no
    # fact survives a callback, mutation, transaction or authority boundary.
    unique = {
        (window.relation_types[0], window.target_type, window.target_id): index
        for index, (window, count) in enumerate(windows)
        if count == 1
    }
    for kind, participants in required_relations:
        index = next(
            (
                unique[key]
                for participant in participants
                if (key := (kind, participant.target_type.value, participant.target_id)) in unique
            ),
            None,
        )
        if index is None:
            selectors.append(RelationMatch(kind, participants))
            expected.append((1, "match", None))
        else:
            expected[index] = (1, "window", participants)
    return required_branes, tuple(selectors), tuple(expected)


def _require_history_graphs(branes, relations, conversation_id, candidates):
    plans = tuple(_history_graph_selectors(conversation_id, candidate) for candidate in candidates)
    required = tuple(item for brane_set, _, _ in plans for item in brane_set)
    identities = tuple(dict.fromkeys(identity for identity, _ in required))
    read = getattr(branes, "get_branes", None)
    values = (
        read(identities)
        if callable(read)
        else tuple(branes.get_brane(identity) for identity in identities)
    )
    if len(values) != len(identities):
        raise AgentSessionUnavailable("conversation history brane evidence is incomplete.")
    found = dict(zip(identities, values, strict=True))
    if any(
        found[identity] is None
        or found[identity].id != identity
        or found[identity].brane_type != kind
        for identity, kind in required
    ):
        raise AgentSessionUnavailable("a conversation history brane is unavailable.")
    selectors = tuple(selector for _, group, _ in plans for selector in group)
    expected_counts = tuple(count for _, _, counts in plans for count in counts)
    facts = _history_relation_sets(relations, selectors)
    if len(facts) != len(selectors):
        raise AgentSessionUnavailable("conversation history graph evidence is incomplete.")
    for selector, matching, (expected, kind, participants) in zip(
        selectors, facts, expected_counts, strict=True
    ):
        if len(matching) != expected:
            raise AgentSessionUnavailable(
                "unfinished conversation history has generated output."
                if expected == 0
                else "a conversation history graph has competing relations."
                if kind == "window"
                else "a conversation history graph is incomplete."
            )
        if participants is not None and (
            matching[0].relation_type != selector.relation_types[0]
            or matching[0].participants != participants
        ):
            raise AgentSessionUnavailable("a conversation history graph is incomplete.")


def _history_relation_sets(relations, selectors):
    """One graph's raw relations, consumed before any content-store callback."""
    return relations.read_matches(selectors)


def _participant(role: str, target_id: str, position: int) -> RelationParticipant:
    return RelationParticipant(
        role=role, target_type=RelationTargetType.BRANE, target_id=target_id, position=position
    )


def materialize_turn_history(storage, turn, principal, *, defer_bodies=False, observations=None):
    records = iter_history_before(
        storage.personal_turns.history_before,
        conversation_id=turn.conversation_id,
        before_sequence=turn.accepted_event_sequence,
        principal_scope=principal,
        allowed_profiles=(turn.execution_profile,),
    )
    candidates = tuple(
        ConversationHistoryTurnCandidate(
            turn_id=record.turn_id,
            accepted_event_sequence=record.accepted_event_sequence,
            submitted_message_id=record.submitted_message_id,
            submitted_content_object_id=record.submitted_content_object_id,
            output_message_id=record.output_message_id,
            output_content_object_id=record.output_content_object_id,
            state=record.state,
        )
        for record in records
    )
    branes, relations = storage.branes, storage.relations
    return _materialize_bounded_conversation_history(
        branes=branes,
        relations=relations,
        objects=storage.structured_content,
        conversation_id=turn.conversation_id,
        candidates=candidates,
        defer_bodies=defer_bodies, storage=storage, observations=observations,
    )
