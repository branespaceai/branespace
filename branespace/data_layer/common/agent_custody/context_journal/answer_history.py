"""Fresh history rows selected by the answer writer, available only in its original read segment."""

from dataclasses import dataclass

from branespace.data_layer.common.agent_custody.context_currentness.history_graph import (
    history_count_statement,
)
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import selector_table
from branespace.data_layer.common.agent_custody.turns import personal_reads
from branespace.data_layer.common.agent_custody.turns.records import SELECTION_FIELDS, TURN_FIELDS
from branespace.data_layer.common.transactions.admission_rows import phase_record_observations
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)


def history_parts(native, phase, turn_ids, graph):
    personal = phase.session.personal_turns
    adapter = personal._read_adapter
    if (
        type(turn_ids) is not tuple
        or not 1 <= len(turn_ids) <= 512
        or type(graph) is not tuple
        or len(graph) != 3
        or any(type(items) is not tuple for items in graph)
        or type(adapter) is not personal_reads.PersonalTurnReadAdapter
        or not adapter._share_records(personal)
        or not adapter._inventory_program(personal, phase.observation.history)
        or personal_reads._inventory_rows is not personal_reads._INVENTORY_ROWS
        or phase_record_observations(phase) is None
    ):
        return None
    try:
        if len({validate_uuid("turn_id", item) for item in turn_ids}) != len(turn_ids):
            return None
    except AgentSessionTurnValidationError:
        return None
    counts = history_count_statement(*graph, native.dialect)
    if counts is None:
        return None
    ids, params = selector_table(
        "answer_turn_ids",
        tuple((identity,) for identity in turn_ids),
        ("turn_id",),
        dialect=native.dialect,
    )
    tables, selection = personal_reads.inventory_query(
        native,
        (ids, "requested AS (SELECT turn_id FROM rel_set_answer_turn_ids)"),
        params,
    )
    tables.append("answer_prior_turns AS (" + selection + ")")
    cohort = "history_transition_id" if native.dialect == "sqlite" else "history_id"
    fields = (
        "inventory_turn_id",
        *("ctx_turn_" + name for name in (*TURN_FIELDS, *SELECTION_FIELDS, cohort)),
        "lifecycle_rows",
        "attachment_rows",
        "ptr_transition",
        "ptr_exclusions",
        "ptr_attachment_graph",
    )
    turns = (
        tables,
        [
            "SELECT 'answer_prior_turn' AS record_role,inventory_turn_id AS record_key,"
            "0 AS record_position FROM answer_prior_turns"
        ],
        [f"ah.{name} AS ah_{name}" for name in fields],
        [
            "LEFT JOIN answer_prior_turns ah ON k.record_role='answer_prior_turn' AND ah.inventory_turn_id=k.record_key"
        ],
        params,
    )
    graph_ctes, graph_query, graph_params = counts
    dual = " FROM dual" if native.dialect == "oracle" else ""
    graph_part = (
        (*graph_ctes, "answer_prior_counts AS (" + graph_query + ")"),
        [
            "SELECT 'answer_prior_graph' AS record_role,'1' AS record_key,0 AS record_position"
            + dual
        ],
        ["ag.brane_count AS ah_brane_count", "ag.graph_count AS ah_graph_count"],
        ["LEFT JOIN answer_prior_counts ag ON k.record_role='answer_prior_graph'"],
        graph_params,
    )
    return turns, graph_part


@dataclass(frozen=True)
class _AnswerHistoryRows:
    cut: tuple
    rows: dict
    graph: tuple
    counts: tuple


def _cut(phase):
    return phase.clock_segment(), phase._read_record_witness()


def retain_rows(phase, selectors, rows):
    turn_ids, graph = selectors
    inventory = {}
    counts = []
    for row in rows:
        if row["record_role"] == "answer_prior_turn":
            identity = row["record_key"]
            if (
                identity in inventory
                or row["ah_inventory_turn_id"] != identity
                or row["record_position"] != 0
            ):
                return False
            inventory[identity] = {
                key[3:]: value for key, value in row.items() if key.startswith("ah_")
            }
        elif row["record_role"] == "answer_prior_graph":
            counts.append(
                {"brane_count": row["ah_brane_count"], "graph_count": row["ah_graph_count"]}
            )
    if (
        set(inventory) != set(turn_ids)
        or len(counts) != 1
        or any(type(value) is not int for value in counts[0].values())
    ):
        return False
    phase._answer_history = _AnswerHistoryRows(_cut(phase), inventory, graph, tuple(counts))
    return True


def _observed(phase):
    owner = getattr(phase, "_answer_history", None)
    if (
        type(owner) is _AnswerHistoryRows
        and phase_record_observations(phase) is not None
        and owner.cut == _cut(phase)
    ):
        return owner
    return None


def observed_inventory(personal, identities):
    phase = getattr(personal._transactions, "_storage_phase", None)
    owner = _observed(phase)
    if (
        owner is None
        or personal is not phase.session.personal_turns
        or not all(key in owner.rows for key in identities)
    ):
        return None
    return personal_reads.inventory_records(
        tuple(owner.rows[key] for key in identities), identities
    )


def observed_graph_counts(session, required, selectors, expected):
    phase = getattr(session.transactions, "_storage_phase", None)
    owner = _observed(phase)
    if (
        owner is not None
        and phase.session is session
        and owner.graph == (required, selectors, expected)
    ):
        return owner.counts
    return None
