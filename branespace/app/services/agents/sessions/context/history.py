"""Complete eligible history materialization over caller-owned read stores.

The caller owns current authority, candidate acquisition, and the surrounding
transaction. This module validates graph and object evidence without recording
selection events or changing turn state.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from functools import partial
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


def history_body_reader(session, observations, conversation_id):
    if observations is None:
        return None
    return partial(observed_history_bodies, session, observations, conversation_id)


def observed_history_bodies(
    session, observations, conversation_id, selectors, *, store, refresh=False
):
    """Borrow message bytes only from the original protected content store in this prompt."""
    if (
        observations is None
        or observations._closed
        or not selectors
        or len(selectors) > 512
        or _read_history_content is not _ORIGINAL_HISTORY_READ
        or MessageContentReader.get_bounded is not _ORIGINAL_READER
    ):
        return None
    eligible = getattr(session, "can_observe_message_content", None)
    if not callable(eligible) or not eligible(store):
        return None

    def read():
        decoded = MessageContentDecode()
        values = {}
        total = 0
        unique = tuple(dict.fromkeys(selectors))
        with message_content_batch(store, unique) as content_store:
            for identity, revision in unique:
                raw = _read_history_content(
                    MessageContentReader(content_store, identity), ObjectId(revision)
                )
                total += len(raw)
                if total > 8 * 1024 * 1024:
                    return None
                values[identity, revision] = (len(raw), *decoded.summary(raw))
        return values

    return observations.history_bodies(session, conversation_id, selectors, read, refresh=refresh)


_ORIGINAL_HISTORY_READ = _read_history_content
_ORIGINAL_READER = MessageContentReader.get_bounded


def complete_history_before(store, **selectors):
    """Acquire the complete prefix from its owner under the caller's snapshot."""
    acquire = getattr(type(store), "complete_history_before", None)
    if acquire is not None:
        records = acquire(store, **selectors)
        if records is not NotImplemented:
            return records
    return iter_history_before(store.history_before, **selectors)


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
    read_verified_bodies=None,
    read_graph_counts=None,
    creation_events=None,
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
        read_graph_counts=read_graph_counts,
        creation_events=creation_events,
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
    try:
        verified = (
            None if read_verified_bodies is None else read_verified_bodies(selectors, store=objects)
        )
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
    with (
        message_content_batch(objects, selectors) if verified is None else nullcontext(objects)
    ) as content_store:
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
                        size, (blocks, text_metadata, characters) = (
                            len(content),
                            decoded.summary(content),
                        )
                        del content
                    else:
                        size, blocks, text_metadata, characters = verified[
                            message_ids[index], str(object_id)
                        ]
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
            selected_turns=tuple(candidate for candidate, *_ in ordered)
            if len(ordered) <= 512
            else (),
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


def _require_history_candidate_graphs(
    *, branes, relations, conversation_id, candidates, read_graph_counts=None, creation_events=None
):
    for candidate in candidates:
        _require_history_candidate_state(candidate)
    return _require_history_graphs(
        branes, relations, conversation_id, candidates, read_graph_counts, creation_events
    )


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


def _require_turn_content_graph(
    *, branes, relations, conversation_id, candidate, read_graph_counts=None
):
    _require_history_graphs(branes, relations, conversation_id, (candidate,), read_graph_counts)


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


def matches_turn_view_graph(conversation_id, turn, nodes, edges):
    """Verify the ordinary history selectors against the complete bounded local turn graph."""
    required, selectors, expected = _history_graph_selectors(conversation_id, turn)
    found = {node.id: node.brane_type for node in nodes}
    if any(found.get(identity) != kind for identity, kind in required):
        return False
    for selector, (count, _, participants) in zip(selectors, expected, strict=True):
        if type(selector) is RelationMatch:
            matching = tuple(
                edge
                for edge in edges
                if edge.relation_type == selector.relation_type
                and edge.participants == selector.participants
            )
        else:
            matching = tuple(
                edge
                for edge in edges
                if edge.relation_type in selector.relation_types
                and any(
                    p.target_type.value == selector.target_type
                    and p.target_id == selector.target_id
                    for p in edge.participants
                )
            )
        if (
            len(matching) != count
            or any(edge.weight != 1 or edge.schema_version != 1 for edge in matching)
            or participants is not None
            and matching[0].participants != participants
        ):
            return False
    return True


def history_graph_request(conversation_id, candidates):
    plans = tuple(_history_graph_selectors(conversation_id, candidate) for candidate in candidates)
    required = tuple(item for brane_set, _, _ in plans for item in brane_set)
    selectors = tuple(selector for _, group, _ in plans for selector in group)
    expected_counts = tuple(count for _, _, counts in plans for count in counts)
    return required, selectors, expected_counts


def _require_history_graphs(
    branes, relations, conversation_id, candidates, read_graph_counts=None, creation_events=None
):
    required, selectors, expected_counts = history_graph_request(conversation_id, candidates)
    if creation_events is not None:
        # A private transcript also proves unique ownership of each turn and
        # message. Replace the exact-match lookup with its stricter target window.
        if not required:
            required = ((conversation_id, CORE_CONVERSATION_BRANE_TYPE),)
        expected_counts = tuple(
            (1, "window", selector.participants) if type(selector) is RelationMatch else evidence
            for selector, evidence in zip(selectors, expected_counts, strict=True)
        )
        selectors = tuple(
            RelationTargetWindow(
                "brane", selector.participants[-1].target_id, (selector.relation_type,), 2
            )
            if type(selector) is RelationMatch
            else selector
            for selector in selectors
        )
    elif candidates:
        session = getattr(read_graph_counts, "__self__", None)
        if (
            session is not None
            and getattr(session, "branes", None) is branes
            and getattr(session, "relations", None) is relations
        ):
            unique = tuple(dict.fromkeys(required))
            counts = read_graph_counts(unique, selectors, expected_counts)
            if counts == (len(unique), len(selectors)):
                return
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

    if creation_events is not None:
        from branespace.kernel.services.branes.identity_facts import (
            require_brane_fact,
            require_relation_fact,
        )

        canonical = tuple(
            (matches[0], selector.relation_types[0], participants)
            for selector, matches, (_, _, participants) in zip(
                selectors, facts, expected_counts, strict=True
            )
            if participants is not None
        )
        sources = tuple(
            dict.fromkeys(
                [brane.source_event_id for brane in found.values()]
                + [relation.source_event_id for relation, _, _ in canonical]
            )
        )
        events = creation_events.get_events(sources)
        if len(events) != len(sources):
            raise AgentSessionUnavailable("Conversation history creation evidence is incomplete.")
        creations = dict(zip(sources, events, strict=True))
        for identity, kind in dict.fromkeys(required):
            brane = found[identity]
            require_brane_fact(brane, creations[brane.source_event_id], brane_type=kind)
        for relation, kind, participants in canonical:
            require_relation_fact(
                relation,
                creations[relation.source_event_id],
                relation_type=kind,
                participants=participants,
            )


def _history_relation_sets(relations, selectors):
    """One graph's raw relations, consumed before any content-store callback."""
    return relations.read_matches(selectors)


def _participant(role: str, target_id: str, position: int) -> RelationParticipant:
    return RelationParticipant(
        role=role, target_type=RelationTargetType.BRANE, target_id=target_id, position=position
    )


def materialize_turn_history(storage, turn, principal, *, defer_bodies=False, observations=None):
    records = complete_history_before(
        storage.personal_turns,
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
        defer_bodies=defer_bodies,
        read_verified_bodies=history_body_reader(storage, observations, turn.conversation_id),
        read_graph_counts=getattr(storage, "history_graph_counts", None),
    )
