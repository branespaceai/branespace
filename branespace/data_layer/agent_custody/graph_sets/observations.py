"""One private native owner for a pinned, callback-free graph acquisition.

Only nested record getters borrow its witness. Explicit callback checkpoints
remain native, and no result or memo escapes before the final native check.
"""

from contextlib import contextmanager

from branespace.data_layer.transactions.canonical_commands import command_implementations_current
from branespace.data_layer.transactions.observations import (
    TransactionObservations,
    detached,
    fixed_writer_reads_excluded,
    native_readers_match,
)
from branespace.data_layer.transactions.phase import StorageObservationPhase
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def read_canonical_inventory(store, key, read, *, participant, implementations,
                             dependencies, additional_readers=()):
    """Reuse a complete canonical inventory under its original selected owner.

    The caller retains its native read boundary. This helper does not classify
    writes as unrelated: every mutation ends prompt reuse through the complete
    counter, and the phase memo independently keeps its original native witness.
    A substituted native reader executes normally, without either memo.
    """
    transactions = store._transactions
    phase = transactions._storage_phase
    if type(phase) is not StorageObservationPhase:
        return read()
    session = phase.session
    if getattr(session, participant) is not store:
        return read()
    owners = (store, *additional_readers)
    if (not command_implementations_current(dependencies, participants=owners)
            or not native_readers_match(owners, implementations, store._connection)):
        return read()
    if (session.transactions is not transactions or session._connection is not store._connection
            or any(getattr(owner, "_transactions", None) not in (None, transactions)
                   for owner in owners)):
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
            return read()
        return records.read(fact_key, read)
    # None deliberately selects the complete counter, not a finite domain that
    # can bridge a classified local writer. Inventory contains current absence
    # facts as well as historical provenance. Do not nest the phase memo here:
    # explicit prompt discard must force acquisition even if its phase survives.
    return detached(observation.read_in_session(
        session, ("canonical_inventory", fact_key), read, dependency=None,
        retain=lambda value: type(value) is tuple and len(value) <= 4096))


@contextmanager
def fixed_graph_reads(session):
    """Called only after the complete concrete reader implementation is pinned.

    Immutable snapshots exclude other-process changes. A mutable writer must
    already exclude *all* writers, including raw projection writes; native
    transaction/STEP_ID equality alone is insufficient on READ COMMITTED.
    """
    transactions = session.transactions
    phase = transactions._storage_phase
    if (type(phase) is not StorageObservationPhase or phase.session is not session
            or phase.scope is not None and not fixed_writer_reads_excluded(session)):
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
        if (transactions._storage_phase is not phase or session.transactions is not transactions
                or transactions.observations is not records or phase._read_records is not records):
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
