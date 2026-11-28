"""Reuse only exact published source coverage under the same selected bindings."""

from dataclasses import asdict

from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import canonical_coverage
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_EVENT_SOURCE,
    CONTEXT_OPERATION_STARTED,
)
from branespace.kernel.ports.models.context_journal import ContextBeginCommand

from . import readback
from .journal import ContextJournal, _journal_transaction


def _candidates(session, owner, target, compactor, revision, before):
    return session.conversations.read_context_operation_candidates(
        conversation_id=owner.conversation_id,
        model_target=target,
        compaction_provider_id=compactor.provider_id,
        compaction_revision=compactor.configuration_revision,
        profile_revision=revision,
        limit=100,
        before_sequence=before,
        prefer_summary_candidates=True,
    )


def start_context_journal(owner, units, *, target, compactor, profile, actor_id, inspect_cache):
    """The common empty lookup and journal start use the same current configuration."""
    fields = dict(
        principal=owner.principal,
        conversation_id=owner.conversation_id,
        actor_id=actor_id,
        model_target=target,
        compaction_provider_id=profile.document.compaction_provider_id,
        profile_revision=profile.revision,
        process_generation=owner.generation_id,
        **owner.journal_parent,
    )
    with _journal_transaction(
        owner.storage_provider, admitted=True, expected_history=getattr(owner, "history_pin", None)
    ) as (session, scope):
        history = session.admitted_history
        session.require_participants(scope)
        compactor.require_in_session(session, scope=scope)
        if (
            not units
            or not inspect_cache
            or not _candidates(session, owner, target, compactor, profile.revision, None)
        ):
            command = ContextBeginCommand(
                **fields, compaction_revision=compactor.configuration_revision
            )
            operation_id = session.apply_context_begin(command, scope=scope)
        else:
            operation_id = None
    if operation_id is not None:
        journal = ContextJournal.from_committed_begin(
            owner.storage_provider, command, operation_id, expected_history=history
        )
        return units, {}, journal
    # A candidate may require reading and validating every covered source. Release
    # the writer during that work and acquire fresh authority at the actual start.
    selected, summaries = reusable_context(
        owner, units, target=target, compactor=compactor, profile_revision=profile.revision
    )
    journal = ContextJournal.begin(
        storage_provider=owner.storage_provider,
        **fields,
        require_authority=compactor.require_in_session,
        compaction_revision=compactor.configuration_revision,
        expected_history=history,
    )
    return selected, summaries, journal


def _reusable_prefix_end(units, current, coverage):
    """Return the unit boundary matching `coverage`, or None when not a reusable prefix."""
    if current[: len(coverage)] != coverage:
        return None
    # Fresh consumers provide one whole canonical source per unit.
    # A prior generation must end at a complete source boundary.
    last = coverage[-1] if coverage else None
    position = 0
    if last is not None:
        end = next(
            (
                i
                for i, unit in enumerate(units)
                if unit.sources
                and (
                    unit.sources[-1].source_id,
                    unit.sources[-1].source_revision,
                    unit.sources[-1].end,
                )
                == (last.source_id, last.source_revision, last.end)
            ),
            None,
        )
        if end is None:
            return None
        position = end + 1
    if canonical_coverage(span for unit in units[:position] for span in unit.sources) != coverage:
        return None
    return position


def reusable_context(owner, units, *, target, compactor, profile_revision, inspect_cache=True):
    """A cache miss changes cost, never coverage. Corrupt evidence is an error."""
    if not units and compactor._selection is not None:
        return units, {}
    before = None
    with readback._context_read_session(owner.storage_provider) as session:
        # A warm model-fact hit has not called the provider preparer, whose
        # guard used to select compaction settings incidentally. Select them
        # explicitly in this host stage's read, before consulting its revision.
        compactor.require_in_session(session, scope=None)
        if not units or not inspect_cache:
            return units, {}
        current = canonical_coverage(span for unit in units for span in unit.sources)
        target_fields = asdict(target)
        while True:
            page = _candidates(session, owner, target, compactor, profile_revision, before)
            if not page:
                return units, {}
            for candidate in page:
                start = candidate.payload
                operation = start.get("operation_id")
                if (
                    candidate.event_type != CONTEXT_OPERATION_STARTED
                    or candidate.source != CONTEXT_EVENT_SOURCE
                    or type(operation) is not str
                    or not operation
                    or start.get("conversation_id") != owner.conversation_id
                    or start.get("model_target") != target_fields
                    or start.get("compaction_provider_id") != compactor.provider_id
                    or "compaction_revision" not in start
                    or start["compaction_revision"] != compactor.configuration_revision
                    or start.get("profile_revision") != profile_revision
                ):
                    raise ContextBudgetError("context cache operation evidence invalid")
                # Exact operation history detects duplicate starts even when another
                # occurrence carries different bindings or lies on another page.
                starts = session.events.list_events_by_type(
                    event_types=(CONTEXT_OPERATION_STARTED,),
                    operation_id=operation,
                )
                if len(starts) != 1 or starts[0] != candidate:
                    raise ContextBudgetError("context cache operation evidence invalid")
                journal = ContextJournal(
                    storage_provider=owner.storage_provider,
                    principal=owner.principal,
                    conversation_id=owner.conversation_id,
                    operation_id=operation,
                    actor_id=None,
                )
                cached = readback._read_generation_in_session(
                    journal,
                    session,
                    read_source=owner.read_source,
                    summaries_only=True,
                    accept_coverage=lambda coverage: (
                        _reusable_prefix_end(units, current, coverage) is not None
                    ),
                )
                if cached is None or not cached[2]:
                    continue
                _, previous, summaries = cached
                coverage = canonical_coverage(span for unit in previous for span in unit.sources)
                position = _reusable_prefix_end(units, current, coverage)
                if position is None:
                    continue
                originals = {unit.sources: unit for unit in units[:position]}
                restored = tuple(
                    unit if unit.role == "summary" else originals.get(unit.sources, unit)
                    for unit in previous
                )
                return (*restored, *units[position:]), summaries
            cursor = min(event.sequence for event in page)
            if before is not None and cursor >= before:
                raise ContextBudgetError("context cache cursor did not advance")
            before = cursor
