"""Supply the actual worker frontier and its first changed candidates at one native observation."""

from dataclasses import dataclass

from branespace.data_layer.agent_custody.availability.idle_proof import NoWorkLease
from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from .candidates import worker_frontier_query, worker_page

_FRONTIER = ("sequence", "id", "turn_projection_revision", "has_active")


@dataclass(frozen=True, slots=True)
class WorkerVisit:
    prior: tuple | None
    fields: tuple
    parts: tuple


def worker_visit(session):
    proof = session.personal_turns._no_work_proof
    if type(proof) is not NoWorkLease:
        return None
    prior = proof.frontier()
    native = _Native(session._fact_components.dialect)
    frontier = (
        ("wc_frontier AS (" + worker_frontier_query(native) + ")",),
        (
            "SELECT 'visit_worker_frontier' AS record_role,'1' AS record_key,0 AS record_position FROM wc_frontier",
        ),
        tuple(f"wf.{key} AS wf_{key}" for key in _FRONTIER),
        ("LEFT JOIN wc_frontier wf ON k.record_role='visit_worker_frontier'",),
        {},
    )
    if prior is None:
        return WorkerVisit(None, (), (frontier,))
    ctes, records, values = worker_page(native, prior, None, 4)
    history = (
        "candidate_history_transition_id" if native.dialect == "sqlite" else "candidate_history_id"
    )
    fields = (
        "selected_turn_id",
        "candidate_projected",
        "candidate_state",
        history,
        "sequence",
        "id",
        "event_type",
        "actor_id",
        "source",
        "payload_json",
        "created_at",
    )
    page = (
        (
            *ctes,
            "wc_records AS (" + records + ")",
            "wc_page AS (SELECT w.*,ROW_NUMBER() OVER "
            "(ORDER BY w.selected_turn_id,w.sequence) AS wc_position FROM wc_records w)",
        ),
        (
            "SELECT 'visit_worker_page' AS record_role,'1' AS record_key,wc_position AS record_position FROM wc_page",
        ),
        tuple(f"wp.{key} AS wp_{key}" for key in fields),
        (
            "LEFT JOIN wc_page wp ON k.record_role='visit_worker_page' AND wp.wc_position=k.record_position",
        ),
        values,
    )
    return WorkerVisit(prior, fields, (frontier, page))


def worker_rows(visit, records):
    head = [row for row in records if row["record_role"] == "visit_worker_frontier"]
    if len(head) != 1 or head[0]["record_key"] != "1" or head[0]["record_position"] != 0:
        return (
            None  # The ordinary validator reports missing or contradictory evidence when requested.
        )
    frontier = tuple((key, head[0]["wf_" + key]) for key in _FRONTIER)
    if not visit.fields:
        return frontier, None, None
    rows = sorted(
        (row for row in records if row["record_role"] == "visit_worker_page"),
        key=lambda row: row["record_position"],
    )
    if len(rows) > 36 or any(
        row["record_position"] != i or row["record_key"] != "1" for i, row in enumerate(rows, 1)
    ):
        raise TransactionScopeError("The worker page exceeds its original acquisition.")
    return (
        frontier,
        visit.prior,
        tuple({key: row["wp_" + key] for key in visit.fields} for row in rows),
    )


def admitted_worker_rows(personal):
    from branespace.data_layer.transactions.admission_rows import initial_writer_admission
    from branespace.data_layer.transactions.phase import StorageObservationPhase

    phase = getattr(personal._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session.personal_turns is not personal
        or phase._entry_visit is not phase.observation
        or phase.observation.worker_candidates is None
    ):
        return None
    phase.require_scope(phase.scope)
    if phase.scope is not None and initial_writer_admission(phase) is None:
        return None
    return phase.observation.worker_candidates
