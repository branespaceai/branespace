"""Coherent readback of published context and its normalized canonical lineage."""

import json
from collections import defaultdict

from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import ContextSourceSpan, ContextUnit
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_COVERAGE_RECORDED,
    CONTEXT_GENERATION_BRANE,
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_SUMMARY_BRANE,
    CONTEXT_UNIT_RECORDED,
    OPERATION_CONTEXT_GENERATION,
    SUMMARY_CONTENT,
    SUMMARY_CONTENT_SCHEMA,
    SUMMARY_COVERAGE,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.services.branes.identity_facts import require_relation_fact

from .journal import _require_owned


def _require_link(session, kind, participants):
    relation = session.relations.find_relation_by_type_and_participants(
        relation_type=kind,
        participants=tuple(
            RelationParticipant(role, target, identity, index)
            for index, (role, target, identity) in enumerate(participants, 1)
        ),
    )
    if relation is None:
        raise ContextBudgetError("published context relation unavailable")
    require_relation_fact(
        relation,
        session.events.get_event(relation.source_event_id),
        relation_type=kind,
        participants=relation.participants,
    )
    return relation


def _summary_text(session, principal, summary_id):
    _require_owned(session, summary_id, principal, CONTEXT_SUMMARY_BRANE)
    relations = session.relations.list_relations_for_target_by_types(
        target_type="brane", target_id=summary_id, relation_types=(SUMMARY_CONTENT,), limit=2
    )
    if len(relations) != 1:
        raise ContextBudgetError("summary content reference unavailable")
    relation = relations[0]
    require_relation_fact(
        relation,
        session.events.get_event(relation.source_event_id),
        relation_type=SUMMARY_CONTENT,
        participants=relation.participants,
    )
    if (
        len(relation.participants) != 2
        or relation.participants[0]
        != RelationParticipant("summary", RelationTargetType.BRANE, summary_id, 1)
        or relation.participants[1].role != "content"
        or relation.participants[1].target_type is not RelationTargetType.OBJECT
    ):
        raise ContextBudgetError("summary content reference invalid")
    object_id = ObjectId(relation.participants[1].target_id)
    metadata = session.structured_content.inspect_reference(
        brane_id=summary_id, schema_id=SUMMARY_CONTENT_SCHEMA, object_id=object_id
    )
    content = session.structured_content.read(
        brane_id=summary_id,
        schema_id=SUMMARY_CONTENT_SCHEMA,
        object_id=object_id,
        max_bytes=metadata.size_bytes,
    )
    if content is None:
        raise ContextBudgetError("summary content changed during read")
    value = json.loads(content)
    if (
        type(value) is not dict
        or set(value) != {"text"}
        or type(value["text"]) is not str
        or not value["text"]
    ):
        raise ContextBudgetError("summary content invalid")
    return value["text"]


def require_summary_unit(session, journal, summary_id, unit):
    """Bind reusable text to its canonical coverage in this conversation.

    Adjacency pages are I/O batches, never a limit on summary coverage.
    Caller-owned snapshots/writers keep the evidence coherent while paging.
    """
    text = _summary_text(session, journal.principal, summary_id)
    spans, after, operation_id = [], 0, None
    while True:
        page = session.relations.read_adjacency_window(
            anchor_target_type="brane",
            anchor_target_id=summary_id,
            relation_type=SUMMARY_COVERAGE,
            limit=100,
            after_sequence=after,
        )
        if not page:
            break
        for entry in page:
            if entry.peer_role != "coverage" or entry.peer_target_type != "event":
                continue
            event = session.events.get_event(entry.peer_target_id)
            if event is None or event.event_type != CONTEXT_COVERAGE_RECORDED:
                raise ContextBudgetError("summary coverage evidence unavailable")
            row = event.payload
            if row["summary_id"] != summary_id or row["position"] != len(spans):
                raise ContextBudgetError("summary coverage positions invalid")
            if operation_id is None:
                operation_id = row["operation_id"]
            if row["operation_id"] != operation_id:
                raise ContextBudgetError("summary has competing source operations")
            source = ContextSourceSpan(
                *(row[key] for key in ("source_id", "source_revision", "start", "end"))
            )
            _require_link(
                session,
                SUMMARY_COVERAGE,
                (
                    ("summary", "brane", summary_id),
                    ("source", "brane", source.source_id),
                    ("coverage", "event", event.id),
                ),
            )
            spans.append(source)
        cursor = max(entry.source_event_sequence for entry in page)
        if cursor <= after:
            raise ContextBudgetError("summary coverage cursor did not advance")
        after = cursor
    if not spans or tuple(spans) != unit.sources or text != unit.materialized_text:
        raise ContextBudgetError("summary does not match its canonical content and coverage")
    from .journal import ContextJournal

    ContextJournal(
        storage_provider=journal.provider,
        principal=journal.principal,
        conversation_id=journal.conversation_id,
        operation_id=operation_id,
        actor_id=journal.actor_id,
        require_current=journal._current,
    )._require_owned(session)


def read_generation(journal, *, read_source, summaries_only=False):
    """read_source authorizes each original revision and returns its exact span."""
    with journal.provider.session(readonly=True) as session, session.read_snapshot():
        journal._require_owned(session)
        publications = session.events.list_events_by_type(
            event_types=(CONTEXT_GENERATION_PUBLISHED,), operation_id=journal.operation_id
        )
        if not publications:
            return None
        if len(publications) != 1:
            raise ContextBudgetError("context operation has competing generations")
        publication = publications[0]
        generation_id = publication.payload["generation_id"]
        _require_owned(session, generation_id, journal.principal, CONTEXT_GENERATION_BRANE)
        _require_link(
            session,
            OPERATION_CONTEXT_GENERATION,
            (("operation", "brane", journal.operation_id), ("generation", "brane", generation_id)),
        )
        records = session.events.list_events_by_type(
            event_types=(CONTEXT_UNIT_RECORDED,), operation_id=journal.operation_id
        )
        grouped = defaultdict(list)
        for event in records:
            row = event.payload
            if row["generation_id"] != generation_id or event.sequence >= publication.sequence:
                raise ContextBudgetError("context generation membership invalid")
            grouped[row["position"]].append((row, event.id))
        count = publication.payload["unit_count"]
        if sorted(grouped) != list(range(count)):
            raise ContextBudgetError("context generation positions incomplete")
        # Cache lookup needs only generations containing reusable summaries.
        # summary_count counts new derivations, not inherited summary membership.
        # Inspect metadata before materializing any original body.
        if summaries_only and not any(event.payload["summary_id"] for event in records):
            return None
        units, summaries = [], {}
        for position in range(count):
            entries = grouped[position]
            first = entries[0][0]
            identity_fields = (
                "handle",
                "role",
                "compactable",
                "splittable",
                "content_digest",
                "summary_id",
            )
            spans = []
            for source_position, (row, event_id) in enumerate(entries):
                if row["source_position"] != source_position or any(
                    row[key] != first[key] for key in identity_fields
                ):
                    raise ContextBudgetError("context generation source positions invalid")
                span = ContextSourceSpan(
                    *(row[key] for key in ("source_id", "source_revision", "start", "end"))
                )
                spans.append(span)
                from branespace.kernel.domain.model_context.persistence import GENERATION_UNIT

                _require_link(
                    session,
                    GENERATION_UNIT,
                    (
                        ("generation", "brane", generation_id),
                        ("unit", "brane", row["summary_id"] or span.source_id),
                        ("position", "event", event_id),
                    ),
                )
            # Read/authorize original coverage even when a summary supplies text;
            # deletion or changed source evidence invalidates cached derivation.
            if first["summary_id"] is not None:
                if first["role"] != "summary":
                    raise ContextBudgetError("context unit role invalid")
                # Validate source bodies one at a time. Retaining them together
                # here would duplicate the entire coverage behind one summary.
                for span in spans:
                    read_source(session, span)
                text = _summary_text(session, journal.principal, first["summary_id"])
                summaries[first["handle"]] = first["summary_id"]
            else:
                if first["role"] == "summary":
                    raise ContextBudgetError("summary content missing")
                text = "".join(read_source(session, span) for span in spans)
            unit = ContextUnit(
                first["handle"],
                text,
                first["role"],
                tuple(spans),
                first["compactable"],
                first["splittable"],
            )
            if unit.content_digest != first["content_digest"]:
                raise ContextBudgetError("context unit content does not match its publication")
            if first["summary_id"] is not None:
                require_summary_unit(session, journal, first["summary_id"], unit)
            units.append(unit)
        return generation_id, tuple(units), summaries


def require_recorded_generation_use(
    *,
    events,
    relations,
    branes,
    terminal_id,
    conversation_id,
    turn_id,
    source_message_ids,
):
    """Verify normalized derived-input provenance inside the turn owner's writer.

    Return False only when no generation relation exists. Any partial or foreign
    generation evidence is an error, never permission to fall back to raw lineage.
    """
    from branespace.kernel.domain.model_context.compaction import canonical_coverage
    from branespace.kernel.domain.model_context.persistence import (
        CONTEXT_GENERATION_USED,
        CONTEXT_OPERATION_STARTED,
        GENERATION_MODEL_INPUT,
    )
    from branespace.kernel.services.branes.identity_facts import require_brane_fact

    links = relations.list_relations_for_target_by_types(
        target_type="event",
        target_id=terminal_id,
        relation_types=(GENERATION_MODEL_INPUT,),
        limit=2,
    )
    if not links:
        return False
    if len(links) != 1:
        raise ContextBudgetError("model invocation has competing context generations")
    link = links[0]
    require_relation_fact(
        link,
        events.get_event(link.source_event_id),
        relation_type=GENERATION_MODEL_INPUT,
        participants=link.participants,
    )
    if (
        len(link.participants) != 2
        or link.participants[0].role != "generation"
        or link.participants[0].target_type is not RelationTargetType.BRANE
        or link.participants[1]
        != RelationParticipant("model_invocation", RelationTargetType.EVENT, terminal_id, 2)
    ):
        raise ContextBudgetError("context generation input relation invalid")
    generation = branes.get_brane(link.participants[0].target_id)
    if generation is None:
        raise ContextBudgetError("context generation unavailable")
    require_brane_fact(
        generation,
        events.get_event(generation.source_event_id),
        brane_type=CONTEXT_GENERATION_BRANE,
    )
    terminal = events.get_event(terminal_id)
    uses = events.list_events_by_type(
        event_types=(CONTEXT_GENERATION_USED,),
        invocation_id=terminal.payload["invocation_id"],
    )
    if (
        len(uses) != 1
        or uses[0].payload["generation_id"] != generation.id
        or uses[0].payload["terminal_event_id"] != terminal_id
    ):
        raise ContextBudgetError("context generation use fact invalid")
    operation_id = uses[0].payload["operation_id"]
    starts = events.list_events_by_type(
        event_types=(CONTEXT_OPERATION_STARTED,), operation_id=operation_id
    )
    publications = events.list_events_by_type(
        event_types=(CONTEXT_GENERATION_PUBLISHED,), operation_id=operation_id
    )
    if (
        len(starts) != 1
        or len(publications) != 1
        or starts[0].payload["conversation_id"] != conversation_id
        or starts[0].payload["turn_id"] != turn_id
        or publications[0].payload["generation_id"] != generation.id
        or publications[0].payload["request_digest"] != uses[0].payload["request_digest"]
    ):
        raise ContextBudgetError("context generation conversation binding invalid")
    records = events.list_events_by_type(
        event_types=(CONTEXT_UNIT_RECORDED,), operation_id=operation_id
    )
    coverage = canonical_coverage(
        ContextSourceSpan(
            *(event.payload[key] for key in ("source_id", "source_revision", "start", "end"))
        )
        for event in records
    )
    if tuple(span.source_id for span in coverage) != source_message_ids:
        raise ContextBudgetError("prepared context does not cover the selected conversation")
    return True
