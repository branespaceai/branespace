"""One private native owner for a pinned, callback-free graph acquisition.

Only nested record getters borrow its witness. Explicit callback checkpoints
remain native, and no result or memo escapes before the final native check.
"""

from contextlib import contextmanager

from branespace.data_layer.common.transactions.canonical_commands import (
    command_implementations_current,
)
from branespace.data_layer.common.transactions.observations import (
    TransactionObservations,
    detached,
    fixed_writer_reads_excluded,
    native_readers_match,
)
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def quarantine_predicate(native):
    """Closed predicates over every canonical and projected source of lock evidence."""
    from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
        SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
        SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    )
    from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
        COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
        COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
    )

    kinds = (
        COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
        COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
        SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
        SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    )
    # Include rows in every evidence source, even malformed/orphaned projections.
    # The absence of a reservation alone never proves that a resource is free.
    evidence = [
        "EXISTS (SELECT 1 FROM "
        + native.table("events")
        + " WHERE event_type IN ("
        + ",".join("'" + kind + "'" for kind in kinds)
        + "))"
    ]
    evidence.extend(
        "EXISTS (SELECT 1 FROM " + native.table(table) + ")"
        for table in (
            "computer_execution_operations",
            "agent_run_sequential_computer_operations",
            "computer_execution_physical_resource_reservations",
        )
    )
    return " OR ".join(evidence)


def _quarantine_present(connection, dialect):
    from branespace.data_layer.common.agent_custody.currentness.parents import _read
    from branespace.data_layer.common.agent_custody.turns.graph import _Native

    query = (
        "SELECT CASE WHEN "
        + quarantine_predicate(_Native(dialect))
        + " THEN 1 ELSE 0 END AS inventory_present"
        + (" FROM dual" if dialect == "oracle" else "")
    )
    rows = _read(connection, query, {}, dialect=dialect, bound=1)
    if len(rows) != 1 or rows[0]["inventory_present"] not in (0, 1):
        raise TransactionScopeError("Computer quarantine inventory witness is unavailable.")
    return rows[0]["inventory_present"] == 1


def read_canonical_inventory(
    store, key, read, *, dialect, participant, implementations, dependencies, additional_readers=()
):
    """Reuse a complete canonical inventory under its original selected owner.

    The caller retains its native read boundary. This helper does not classify
    writes as unrelated: every mutation ends prompt reuse through the complete
    counter, and the phase memo independently keeps its original native witness.
    A substituted native reader executes normally, without either memo.
    """
    transactions = store._transactions
    phase = transactions._storage_phase
    owners = (store, *additional_readers)
    if not command_implementations_current(
        dependencies, participants=owners
    ) or not native_readers_match(owners, implementations, store._connection):
        return read()

    def acquire():
        return read() if _quarantine_present(store._connection, dialect) else ()

    # Challenge preparation constructs a separate reader on its active writer.
    # It can ask the same complete existence question directly. Only the owner
    # registered with the phase may retain a result for any subsequent call.
    if transactions._connection is not store._connection:
        return read()
    if type(phase) is not StorageObservationPhase:
        return acquire()
    session = phase.session
    if getattr(session, participant) is not store:
        phase.require_scope(phase.scope)
        return acquire()
    if (
        session.transactions is not transactions
        or session._connection is not store._connection
        or any(
            getattr(owner, "_transactions", None) not in (None, transactions) for owner in owners
        )
    ):
        raise TransactionScopeError("Canonical inventory belongs to another native owner.")
    phase.require_scope(phase.scope)
    records = phase._read_records if phase.scope is None else transactions.observations
    fact_key = (type(store), key)
    observation = getattr(session, "_prompt_observations", None)
    if observation is None:
        # READ COMMITTED writer custody alone cannot exclude another process's
        # raw writes. Only an immutable snapshot or the existing protected
        # all-writer interval may reuse this absence-sensitive inventory.
        if phase.scope is not None and not fixed_writer_reads_excluded(session):
            return acquire()
        return records.read(fact_key, acquire)
    # None deliberately selects the complete counter, not a finite domain that
    # can bridge a classified local writer. Inventory contains current absence
    # facts as well as historical provenance. Do not nest the phase memo here:
    # explicit prompt discard must force acquisition even if its phase survives.
    return detached(
        observation.read_in_session(
            session,
            ("canonical_inventory", fact_key),
            acquire,
            dependency=None,
            allow_snapshot_result=phase.scope is None,
            retain=lambda value: type(value) is tuple and len(value) <= 4096,
        )
    )


@contextmanager
def fixed_graph_reads(session):
    """Called only after the complete concrete reader implementation is pinned.

    Immutable snapshots exclude other-process changes. A mutable writer must
    already exclude *all* writers, including raw projection writes; native
    transaction/STEP_ID equality alone is insufficient on READ COMMITTED.
    """
    transactions = session.transactions
    phase = transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or phase.scope is not None
        and not fixed_writer_reads_excluded(session)
    ):
        yield
        return
    phase.require_scope(phase.scope)
    existing = getattr(phase, "_fixed_graph_records", None)
    if existing is not None:
        if transactions.observations is not existing or phase._read_records is not existing:
            raise TransactionScopeError("Fixed graph acquisition changed its memo owner.")
        yield
        return
    checkpoint = phase.read_checkpoint(phase.scope)
    original = transactions.observations, phase._read_records

    def witness():
        phase.require_scope(phase.scope)
        if (
            transactions._storage_phase is not phase
            or session.transactions is not transactions
            or transactions.observations is not records
            or phase._read_records is not records
        ):
            raise TransactionScopeError("Fixed graph acquisition lost its original owner.")
        return phase, checkpoint

    records = TransactionObservations(witness)
    transactions.observations = phase._read_records = phase._fixed_graph_records = records
    try:
        yield
        witness()
        phase.require_read_unchanged(phase.scope, checkpoint)
    except BaseException:
        for previous in original:
            previous.invalidate()
        raise
    finally:
        records.invalidate()
        transactions.observations, phase._read_records = original
        phase._fixed_graph_records = None
