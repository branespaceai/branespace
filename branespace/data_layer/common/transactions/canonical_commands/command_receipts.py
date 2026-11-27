"""Known receipt-table writes under the selected storage writer."""

from contextlib import contextmanager

from branespace.data_layer.common.transactions.admission_rows import (
    initial_writer_admission,
    phase_record_observations,
    repository_write,
)
from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
from branespace.data_layer.common.transactions.phase import StorageObservationPhase


def expiry_already_checked(store, now):
    """The writer may omit its DELETE only when that same predicate was empty at entry."""
    phase = getattr(store._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.scope is None
        or phase.observation is None
        or phase.session.idempotency is not store
        or phase.session._connection is not store._connection
        or phase._entry_visit is not phase.observation
        or phase.observation.receipt_expiry != (now, False)
    ):
        return False
    return initial_writer_admission(phase) is phase.observation


@contextmanager
def command_receipt_write(store, scope, *, original, counts_all_changes=False):
    transactions = store._transactions
    phase = getattr(transactions, "_storage_phase", None)
    records = kept = None
    if (
        original
        and scope is not None
        and type(phase) is StorageObservationPhase
        and phase.scope is scope
        and phase.observation is not None
        and phase.session.idempotency is store
        and store._connection is phase.session._connection
        and fixed_writer_reads_excluded(phase.session)
        and not phase._repository_write_depth
        and phase_record_observations(phase) is phase._read_records
    ):
        records = phase._read_records
        page = phase.observation.input_rows if counts_all_changes else None
        if (
            page is not None
            and page[0][2] is None
            and initial_writer_admission(phase) is phase.observation
        ):
            selector, rows, columns = page
            records.read(("personal_inputs", ("entry_rows", selector)), lambda: (rows, columns))
        kept = records.before_command_receipt(private_records=counts_all_changes)
    domains = ("catalog", "authorization") if original else ()

    def changed_other_tables():
        nonlocal kept
        kept = None
        interval = getattr(transactions, "_prompt_write_interval", None)
        if interval is not None:
            interval.safe = False

    with repository_write(store, scope, history_unchanged=original, prompt_unchanged=domains):
        yield changed_other_tables
    if kept is not None and transactions._storage_phase is phase and records is phase._read_records:
        records.after_command_receipt(kept)
