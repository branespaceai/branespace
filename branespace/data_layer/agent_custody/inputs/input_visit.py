"""Lend the opening queue read its actual database rows for this exact transaction cut."""

from dataclasses import dataclass

from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.data_layer.transactions.admission_rows import initial_writer_admission
from branespace.data_layer.transactions.observations import fixed_writer_reads_excluded
from branespace.data_layer.transactions.phase import StorageObservationPhase

# Preserve unbounded canonical edits and complete inventories. An extra row
# selects the existing streaming reader before any truncated result is decoded.
_PAGE = 16


@dataclass(frozen=True, slots=True)
class InputVisit:
    principal: object
    identities: tuple
    inventory: str | None
    claim: bool
    fields: tuple
    command_names: tuple
    part: tuple


def input_visit(session, request, principal):
    from .personal_reads import PersonalInputReadAdapter, input_query

    inventory = request.conversation_id if request.queue in ("claim", "inventory") else None
    identities = (request.input_id,) if request.input_id is not None and inventory is None else ()
    if not identities and inventory is None:
        return None
    if session.transactions._scope is not None and not fixed_writer_reads_excluded(session):
        return None
    store = session.personal_inputs
    adapter = store._input_reads
    if type(adapter) is not PersonalInputReadAdapter or not adapter.session_reads_current(store):
        return None
    claim = request.queue == "claim"
    if claim and not adapter.original_claim_readers(store):
        return None
    native = _Native(adapter.dialect)
    ctes, selection, fields, params, command_names = input_query(
        native,
        principal,
        identities,
        inventory,
        joined_links=True,
        include_claim_command=claim,
    )
    suffix = (
        f" OFFSET 0 ROWS FETCH NEXT {_PAGE + 1} ROWS ONLY"
        if adapter.dialect == "sqlserver"
        else f" FETCH FIRST {_PAGE + 1} ROWS ONLY"
        if adapter.dialect == "oracle"
        else f" LIMIT {_PAGE + 1}"
    )
    page = (
        "input_visit_page AS (" + selection + " ORDER BY s.selector_index,e.sequence" + suffix + ")"
    )
    numbered = (
        "input_visit_rows AS (SELECT ivp.*,ROW_NUMBER() OVER (ORDER BY selector_index,fact_sequence) "
        "AS iv_position FROM input_visit_page ivp)"
    )
    part = (
        (ctes, page, numbered),
        (
            "SELECT 'visit_inputs' AS record_role,'1' AS record_key,iv_position AS record_position FROM input_visit_rows",
        ),
        tuple(f"iv.{field} AS iv_{field}" for field in fields),
        (
            "LEFT JOIN input_visit_rows iv ON k.record_role='visit_inputs' AND iv.iv_position=k.record_position",
        ),
        params,
    )
    return InputVisit(principal, identities, inventory, claim, fields, command_names, part)


def input_rows(visit, records):
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    rows = sorted(
        (row for row in records if row["record_role"] == "visit_inputs"),
        key=lambda r: r["record_position"],
    )
    if len(rows) > _PAGE + 1 or any(
        row["record_key"] != "1" or row["record_position"] != index
        for index, row in enumerate(rows, 1)
    ):
        raise TransactionScopeError("The queue admission page is incomplete.")
    if len(rows) > _PAGE:
        return None
    values = tuple({field: row["iv_" + field] for field in visit.fields} for row in rows)
    return (
        (visit.principal, visit.identities, visit.inventory, visit.claim),
        values,
        visit.command_names,
    )


def admitted_input_rows(adapter, store, principal, identities, inventory, claim):
    phase = getattr(store._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.scope is not store._scope
        or phase.session._connection is not store._connection
        or not adapter.session_reads_current(store)
        or claim
        and not adapter.original_claim_readers(store)
    ):
        return None
    # Both reader() and bound() legitimately return a principal-scoped copy of
    # this participant. Its graph, command and history owners must remain exact.
    original = phase.session.personal_inputs
    if type(original) is not type(store) or any(
        getattr(original, attr) is not getattr(store, attr)
        for attr in (
            "_connection",
            "_transactions",
            "_input_reads",
            "_events",
            "_relations",
            "_ownership",
            "_deletions",
            "_identities",
            "_history",
            "_personal_turns",
            "_commands",
            "_branes",
            "_conversations",
        )
    ):
        return None
    phase.require_scope(phase.scope)
    key = principal, identities, inventory, claim
    if (
        phase._entry_visit is phase.observation
        and phase.observation.input_rows is not None
        and (phase.scope is None or initial_writer_admission(phase) is phase.observation)
    ):
        selector, rows, commands = phase.observation.input_rows
        if selector == key:
            return rows, commands
    if phase.scope is not None:
        retained = phase._read_records.retained(("personal_inputs", ("entry_rows", key)))
        if retained is not NotImplemented:
            return retained
    return None
