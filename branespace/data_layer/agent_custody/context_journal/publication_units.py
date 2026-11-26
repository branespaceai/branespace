"""Canonical unit changes; the publication event owns exact ordered metadata."""

from dataclasses import asdict

from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.record_deltas import make_record


def publication_record(command, summaries, acquisition):
    rows = []
    for position, unit in enumerate(command.units):
        summary_id = summaries.get(unit.handle) if unit.role == "summary" else None
        if unit.role == "summary" and summary_id is None:
            raise ContextBudgetError("generation summary unavailable")
        rows.append(
            {
                "position": position,
                "handle": unit.handle,
                "role": unit.role,
                "sources": [asdict(source) for source in unit.sources],
                "compactable": unit.compactable,
                "splittable": unit.splittable,
                "content_digest": unit.content_digest,
                "summary_id": summary_id,
            }
        )
    previous = acquisition.units
    before = [
        (row["handle"], row["summary_id"]) for row in previous if row["summary_id"] is not None
    ]
    after = [(row["handle"], row["summary_id"]) for row in rows if row["summary_id"] is not None]
    return make_record(
        rows,
        key="handle",
        parent=acquisition.ancestors[0] if acquisition.ancestors else None,
        previous=previous,
        force_checkpoint=bool(command.summaries) or before != after,
    )
