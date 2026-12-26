"""Lifecycle checks and bounded facts for sequential failed model diagnostics."""


def run_and_delegation_id(job, runs):
    if len(runs) != 1:
        raise ValueError("sequential Job must own exactly one Run.")
    run = runs[0]
    delegation_id = job.payload.get("delegation_id")
    if type(delegation_id) is not str:
        raise ValueError("sequential Job metadata lacks its delegation id.")
    return run, delegation_id


def require_lifecycle_root(job, run, delegation, prefix):
    if delegation is None or prefix is None:
        raise ValueError("sequential lifecycle root is incomplete.")
    if (
        delegation.scope.job_id != job.id
        or delegation.scope.run_id != run.id
        or prefix.delegation_id != delegation.delegation_id
        or prefix.run_id != run.id
    ):
        raise ValueError("sequential lifecycle root is contradictory.")


def observation_memory_ids(terminals):
    ids = tuple(
        event_id
        for terminal in terminals
        for event_id in (
            terminal.payload.get("memory_intent_event_id"),
            terminal.payload.get("memory_outcome_event_id"),
        )
        if type(event_id) is str
    )
    return tuple(dict.fromkeys(ids))


def prior_recall_id(outer):
    ids = {
        event.payload.get("memory_recall_move_id")
        for event in outer
        if event.payload.get("memory_recall_move_id") is not None
    }
    if len(ids) != 1:
        return None
    recall_id = next(iter(ids))
    return recall_id if type(recall_id) is str else None
