"""Coherent readback of published context and its normalized canonical lineage."""

import json
from collections import defaultdict
from contextlib import contextmanager, nullcontext

from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import (
    ContextSourceSpan,
    ContextUnit,
    canonical_coverage,
)
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_COVERAGE_RECORDED,
    CONTEXT_GENERATION_BRANE,
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_SUMMARY_BRANE,
    CONTEXT_UNIT_RECORDED,
    GENERATION_UNIT,
    OPERATION_CONTEXT_GENERATION,
    SUMMARY_CONTENT,
    SUMMARY_CONTENT_SCHEMA,
    SUMMARY_COVERAGE,
)
from branespace.kernel.domain.model_context.record_deltas import generation_rows
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.message_content import message_content_payload_from_bytes
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.substrate.relations import RelationMatch
from branespace.kernel.services.branes.identity_facts import require_relation_fact

from .journal import _require_owned


def _require_link(session, kind, participants):
    return _require_links(session, ((kind, participants),))[0]


def _link_rows(session, selectors):
    return session.relations.read_matches(selectors)


def _event_rows(session, identities):
    return session.events.get_events(identities)


def _require_links(session, requests):
    """Consume raw link/creation facts before any source-body callback or write."""
    selectors = tuple(
        RelationMatch(
            kind,
            tuple(
                RelationParticipant(role, target, identity, index)
                for index, (role, target, identity) in enumerate(participants, 1)
            ),
        )
        for kind, participants in requests
    )
    rows = _link_rows(session, selectors)
    if len(rows) != len(selectors) or any(len(row) != 1 for row in rows):
        raise ContextBudgetError("published context relation unavailable")
    relations = tuple(row[0] for row in rows)
    events = _event_rows(session, tuple(relation.source_event_id for relation in relations))
    if len(events) != len(relations):
        raise ContextBudgetError("published context creation evidence incomplete")
    for selector, relation, event in zip(selectors, relations, events, strict=True):
        require_relation_fact(
            relation,
            event,
            relation_type=selector.relation_type,
            participants=selector.participants,
        )
    return relations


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
    _require_summary_coverage(session, journal, summary_id, unit, text)


def _require_summary_coverage(session, journal, summary_id, unit, text):
    """Validate coverage against text already read in this exact caller snapshot."""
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
        coverage = tuple(
            entry
            for entry in page
            if entry.peer_role == "coverage" and entry.peer_target_type == "event"
        )
        events = _event_rows(session, tuple(entry.peer_target_id for entry in coverage))
        if len(events) != len(coverage):
            raise ContextBudgetError("summary coverage evidence unavailable")
        links = []
        for event in events:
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
            links.append(
                (
                    SUMMARY_COVERAGE,
                    (
                        ("summary", "brane", summary_id),
                        ("source", "brane", source.source_id),
                        ("coverage", "event", event.id),
                    ),
                )
            )
            spans.append(source)
        _require_links(session, tuple(links))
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
    )._require_owned(session)


@contextmanager
def _context_read_session(provider):
    """Reuse raw facts only inside the exact selected, freshly confirmed read."""
    with (
        provider.phase_session(readonly=True) as phase,
        phase.admitted_read() as (session, _),
    ):
        yield session
    receipt = getattr(session, "_fact_cleanup_receipt", None)
    if receipt is not None and not receipt.confirmed:
        raise ContextBudgetError("context read cleanup is unconfirmed")


_CONTEXT_READ_SESSION = _context_read_session


def read_generation(journal, *, read_source, summaries_only=False):
    """Read one generation under its own selected coherent snapshot."""
    with _context_read_session(journal.provider) as session:
        return _read_generation_in_session(
            journal, session, read_source=read_source, summaries_only=summaries_only
        )


def _generation_metadata(events, publication, *, has_legacy_units=None, window=None):
    if window is None:
        window = events.read_context_record_window(
            namespace=publication.payload.get("parent_operation_id"),
            event_type=CONTEXT_GENERATION_PUBLISHED,
            before_sequence=publication.sequence,
        )
    # A modern publication cannot also claim a conflicting legacy unit graph.
    if has_legacy_units is None:
        has_legacy_units = bool(
            events.list_events_by_type(
                event_types=(CONTEXT_UNIT_RECORDED,),
                operation_id=publication.payload["operation_id"],
                limit=1,
            )
        )
    if has_legacy_units:
        raise ContextBudgetError("context generation has competing unit representations")
    return generation_rows(publication, window=window)


def _read_generation_in_session(
    journal,
    session,
    *,
    read_source,
    summaries_only=False,
    accept_coverage=None,
):
    """Use the caller's exact snapshot; source authorization stays in that scope."""
    session.require_coherent_read()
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
    modern = "record" in publication.payload
    grouped = defaultdict(list)
    if modern:
        metadata = _generation_metadata(session.events, publication)
        if publication.payload.get("conversation_id") != journal.conversation_id:
            raise ContextBudgetError("context generation belongs to another conversation")
        for unit in metadata:
            for index, source in enumerate(unit["sources"]):
                grouped[unit["position"]].append(
                    ({**unit, **source, "source_position": index}, None)
                )
    else:
        records = session.events.list_events_by_type(
            event_types=(CONTEXT_UNIT_RECORDED,), operation_id=journal.operation_id
        )
        for event in records:
            row = event.payload
            if row["generation_id"] != generation_id or event.sequence >= publication.sequence:
                raise ContextBudgetError("context generation membership invalid")
            grouped[row["position"]].append((row, event.id))
    count = publication.payload["unit_count"]
    if sorted(grouped) != list(range(count)):
        raise ContextBudgetError("context generation positions incomplete")
    # Metadata-only lookup skips original bodies when no summary can be reused.
    if summaries_only and not any(rows[0][0]["summary_id"] for rows in grouped.values()):
        return None
    identity_fields = (
        "handle",
        "role",
        "compactable",
        "splittable",
        "content_digest",
        "summary_id",
    )
    validated = []
    for position in range(count):
        entries = grouped[position]
        first = entries[0][0]
        content_digest = first.get("content_digest")
        if (
            type(first["handle"]) is not str
            or not first["handle"]
            or first["role"] not in {"user", "assistant", "summary", "tool_exchange"}
            or type(first["compactable"]) is not bool
            or type(first["splittable"]) is not bool
            or (
                first["splittable"]
                and (not first["compactable"] or first["role"] == "tool_exchange")
            )
            or type(content_digest) is not str
            or len(content_digest) != 64
            or any(c not in "0123456789abcdef" for c in content_digest)
            or (
                first["summary_id"] is not None
                and (type(first["summary_id"]) is not str or not first["summary_id"])
            )
        ):
            raise ContextBudgetError("invalid context unit")
        spans, links = [], []
        for source_position, (row, event_id) in enumerate(entries):
            if row["source_position"] != source_position or any(
                row[key] != first[key] for key in identity_fields
            ):
                raise ContextBudgetError("context generation source positions invalid")
            span = ContextSourceSpan(
                *(row[key] for key in ("source_id", "source_revision", "start", "end"))
            )
            spans.append(span)
            if modern:
                continue
            links.append(
                (
                    GENERATION_UNIT,
                    (
                        ("generation", "brane", generation_id),
                        ("unit", "brane", row["summary_id"] or span.source_id),
                        ("position", "event", event_id),
                    ),
                )
            )
        if not modern:
            _require_links(session, tuple(links))
        if first["summary_id"] is not None:
            if first["role"] != "summary":
                raise ContextBudgetError("context unit role invalid")
        elif first["role"] == "summary":
            raise ContextBudgetError("summary content missing")
        span_tuple = tuple(spans)
        canonical_coverage(span_tuple)
        validated.append((first, span_tuple))
    if accept_coverage is not None:
        coverage = canonical_coverage(span for _, spans in validated for span in spans)
        if not accept_coverage(coverage):
            return None
    units, summaries = [], {}
    for first, spans in validated:
        # Read/authorize original coverage even when a summary supplies text;
        # deletion or changed source evidence invalidates cached derivation.
        if first["summary_id"] is not None:
            # Validate source bodies one at a time. Retaining them together
            # here would duplicate the entire coverage behind one summary.
            for span in spans:
                read_source(session, span)
            text = _summary_text(session, journal.principal, first["summary_id"])
            summaries[first["handle"]] = first["summary_id"]
        else:
            text = "".join(read_source(session, span) for span in spans)
        unit = ContextUnit(
            first["handle"],
            text,
            first["role"],
            spans,
            first["compactable"],
            first["splittable"],
        )
        if unit.content_digest != first["content_digest"]:
            raise ContextBudgetError("context unit content does not match its publication")
        if first["summary_id"] is not None:
            _require_summary_coverage(session, journal, first["summary_id"], unit, text)
        units.append(unit)
    return generation_id, tuple(units), summaries


def require_recorded_generation_use(
    *,
    events,
    relations,
    branes,
    terminal,
    conversation_id,
    turn_id,
    source_message_ids,
    read_generation_use=None,
    observed_use=None,
    generation_window=None,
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

    terminal_id = terminal.id
    from branespace.kernel.ports.models.context_journal import RecordedGenerationUse

    acquired = observed_use
    if acquired is None and read_generation_use is not None:
        acquired = read_generation_use(terminal_id, terminal.payload.get("invocation_id"))
    grouped = type(acquired) is RecordedGenerationUse
    if grouped:
        links = () if acquired.link is None else (acquired.link,)
    else:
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
    if (
        len(link.participants) != 2
        or link.participants[0].role != "generation"
        or link.participants[0].target_type is not RelationTargetType.BRANE
        or link.participants[1]
        != RelationParticipant("model_invocation", RelationTargetType.EVENT, terminal_id, 2)
    ):
        raise ContextBudgetError("context generation input relation invalid")
    generation = (
        acquired.generation if grouped else branes.get_brane(link.participants[0].target_id)
    )
    if generation is None or generation.id != link.participants[0].target_id:
        raise ContextBudgetError("context generation unavailable")
    link_source, generation_source = (
        (acquired.link_source, acquired.generation_source)
        if grouped
        else events.get_events((link.source_event_id, generation.source_event_id))
    )
    require_relation_fact(
        link,
        link_source,
        relation_type=GENERATION_MODEL_INPUT,
        participants=link.participants,
    )
    require_brane_fact(
        generation,
        generation_source,
        brane_type=CONTEXT_GENERATION_BRANE,
    )
    uses = (
        acquired.uses
        if grouped
        else events.list_events_by_type(
            event_types=(CONTEXT_GENERATION_USED,),
            invocation_id=terminal.payload["invocation_id"],
        )
    )
    if (
        len(uses) != 1
        or uses[0].event_type != CONTEXT_GENERATION_USED
        or uses[0].payload["invocation_id"] != terminal.payload["invocation_id"]
        or uses[0].payload["generation_id"] != generation.id
        or uses[0].payload["terminal_event_id"] != terminal_id
    ):
        raise ContextBudgetError("context generation use fact invalid")
    operation_id = uses[0].payload["operation_id"]
    lifecycle = (
        acquired.lifecycle
        if grouped
        else events.list_events_by_type(
            event_types=(CONTEXT_OPERATION_STARTED, CONTEXT_GENERATION_PUBLISHED),
            operation_id=operation_id,
            limit=3,
        )
    )
    starts = tuple(event for event in lifecycle if event.event_type == CONTEXT_OPERATION_STARTED)
    publications = tuple(
        event for event in lifecycle if event.event_type == CONTEXT_GENERATION_PUBLISHED
    )
    if (
        len(starts) != 1
        or len(publications) != 1
        or any(event.payload["operation_id"] != operation_id for event in lifecycle)
        or starts[0].payload["conversation_id"] != conversation_id
        or starts[0].payload["turn_id"] != turn_id
        or publications[0].payload["generation_id"] != generation.id
        or publications[0].payload["request_digest"] != uses[0].payload["request_digest"]
    ):
        raise ContextBudgetError("context generation conversation binding invalid")
    if "record" in publications[0].payload:
        rows = _generation_metadata(
            events,
            publications[0],
            has_legacy_units=acquired.has_legacy_units if grouped else None,
            window=generation_window,
        )
        if publications[0].payload.get("conversation_id") != conversation_id:
            raise ContextBudgetError("context generation conversation binding invalid")
        coverage = canonical_coverage(
            ContextSourceSpan(**source) for row in rows for source in row["sources"]
        )
    else:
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


def _require_private_owner(owner, identity, ownership, conversation, creation):
    from branespace.kernel.services.branes.identity_facts import require_brane_fact

    if (
        identity is None
        or (identity.principal_id, identity.private_space_id)
        != (owner.principal.principal_id, owner.principal.private_space_id)
        or ownership is None
        or (
            ownership.resource_id,
            ownership.principal_id,
            ownership.private_space_id,
        )
        != (owner.conversation_id, owner.principal.principal_id, owner.principal.private_space_id)
        or conversation is None
        or conversation.id != owner.conversation_id
    ):
        raise ContextBudgetError("context private ownership changed")
    require_brane_fact(
        conversation,
        creation,
        brane_type="core.conversation",
    )


def _require_context_owner_facts(owner, facts, selector):
    """Pure private-conversation proof shared by the existing two context owners."""
    from branespace.kernel.ports.models.currentness import ContextCurrentnessFacts

    if type(facts) is not ContextCurrentnessFacts or (
        facts.request.owner != selector
        or facts.request.principal != owner.principal
        or facts.request.conversation_id != owner.conversation_id
        or facts.authority.request != facts.request.authority
    ):
        raise ContextBudgetError("context private ownership changed")
    _require_private_owner(
        owner,
        facts.authority.identity,
        facts.ownership,
        facts.conversation,
        facts.conversation_creation,
    )


def _slice_message_content(source, content, decoded):
    blocks = (
        tuple(block["text"] for block in message_content_payload_from_bytes(content)["blocks"])
        if decoded is None
        else decoded.blocks(content)
    )
    text = "\n\n".join(blocks)
    if source.end > len(text):
        raise ContextBudgetError("context source coverage changed")
    return text[source.start : source.end]


def _message_graph_facts(session, sources, conversation_id, *, owner=None):
    acquire = getattr(session, "context_message_graphs", None)
    observed = getattr(owner, "prompt_observations", None)
    binding = (
        nullcontext() if observed is None or observed._closed else observed.bind_session(session)
    )
    with binding:
        facts = (
            NotImplemented
            if not callable(acquire)
            else acquire(sources, conversation_id=conversation_id)
        )
    if facts is NotImplemented:
        return session.branes.get_branes(tuple(source.source_id for source in sources)), None
    from branespace.kernel.ports.models.currentness import ContextMessageGraphFacts

    if len(facts) != len(sources) or any(
        type(fact) is not ContextMessageGraphFacts for fact in facts
    ):
        raise ContextBudgetError("context source acquisition is invalid")
    return tuple(fact.message for fact in facts), facts
