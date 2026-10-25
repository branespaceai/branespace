"""Reuse only exact published source coverage under the same selected bindings."""

from dataclasses import asdict

from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import canonical_coverage
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_EVENT_SOURCE,
    CONTEXT_OPERATION_STARTED,
    CONVERSATION_CONTEXT_OPERATION,
)

from .journal import ContextJournal
from .readback import _require_link, read_generation


def reusable_context(owner, units, *, target, compactor, profile_revision):
    """A cache miss changes cost, never coverage. Corrupt evidence is an error."""
    if not units:
        return units, {}
    before = None
    with owner.storage_provider.session(readonly=True) as session, session.read_snapshot():
        owner.require_in_session(session)
        while True:
            page = session.relations.read_adjacency_window(
                anchor_target_type="brane",
                anchor_target_id=owner.conversation_id,
                relation_type=CONVERSATION_CONTEXT_OPERATION,
                limit=100,
                before_sequence=before,
            )
            if not page:
                return units, {}
            for entry in page:
                if entry.peer_role != "operation" or entry.peer_target_type != "brane":
                    raise ContextBudgetError("context cache relation invalid")
                operation = entry.peer_target_id
                _require_link(
                    session,
                    CONVERSATION_CONTEXT_OPERATION,
                    (
                        ("conversation", "brane", owner.conversation_id),
                        ("operation", "brane", operation),
                    ),
                )
                starts = session.events.list_events_by_type(
                    event_types=(CONTEXT_OPERATION_STARTED,),
                    operation_id=operation,
                )
                if len(starts) != 1 or starts[0].source != CONTEXT_EVENT_SOURCE:
                    raise ContextBudgetError("context cache operation evidence invalid")
                start = starts[0].payload
                if (
                    start["model_target"] != asdict(target)
                    or start["compaction_provider_id"] != compactor.provider_id
                    or start["compaction_revision"] != compactor.configuration_revision
                    or start["profile_revision"] != profile_revision
                ):
                    continue
                journal = ContextJournal(
                    storage_provider=owner.storage_provider,
                    principal=owner.principal,
                    conversation_id=owner.conversation_id,
                    operation_id=operation,
                    actor_id=None,
                    require_current=owner.require_current,
                )
                cached = read_generation(
                    journal, read_source=owner.read_source, summaries_only=True
                )
                if cached is None or not cached[2]:
                    continue
                _, previous, summaries = cached
                coverage = canonical_coverage(span for unit in previous for span in unit.sources)
                current = canonical_coverage(span for unit in units for span in unit.sources)
                if current[: len(coverage)] != coverage:
                    continue
                # Fresh consumers provide one whole canonical source per unit.
                # A prior generation must end at a complete source boundary.
                position, covered = 0, ()
                while len(covered) < len(coverage) and position < len(units):
                    covered = canonical_coverage((*covered, *units[position].sources))
                    position += 1
                if covered != coverage:
                    continue
                originals = {unit.sources: unit for unit in units[:position]}
                restored = tuple(
                    unit if unit.role == "summary" else originals.get(unit.sources, unit)
                    for unit in previous
                )
                return (*restored, *units[position:]), summaries
            cursor = min(entry.source_event_sequence for entry in page)
            if before is not None and cursor >= before:
                raise ContextBudgetError("context cache cursor did not advance")
            before = cursor
