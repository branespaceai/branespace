"""Narrow SQLite snapshot and authoritative transaction-clock routines."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, nullcontext

from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
)

from .admission import SQLiteWriteAdmissionBusy, defer_unstarted_write, translate_writer_refusal
from .unit_of_work import rollback_active_transaction
from .write_queue import SQLiteWriterAdmissionTimeout


@contextmanager
def sqlite_read_snapshot(connection: sqlite3.Connection, *, transactions=None) -> Iterator[None]:
    """Hold one coherent read snapshot and confirm its final rollback."""

    begin_sqlite_read_snapshot(connection, transactions=transactions)
    try:
        yield
    except BaseException:
        try:
            rollback_sqlite_read_snapshot(connection, transactions=transactions)
        except BaseException as rollback_error:
            if transactions is not None:
                transactions.mark_rollback_uncertain(connection)
            raise TransactionRollbackOutcomeUnknownError(
                "SQLite read snapshot rollback could not be confirmed."
            ) from rollback_error
        raise
    else:
        try:
            rollback_sqlite_read_snapshot(connection, transactions=transactions)
        except BaseException:
            if transactions is not None:
                transactions.mark_rollback_uncertain(connection)
            raise


def begin_sqlite_read_snapshot(connection: sqlite3.Connection, *, transactions=None) -> None:
    """Begin one explicit deferred read transaction."""

    if connection.in_transaction:
        raise TransactionError("Cannot start a nested SQLite read snapshot.")
    if transactions is None:
        connection.execute("BEGIN")
    else:
        if transactions._connection is not connection:
            raise TransactionError("Snapshot belongs to another storage participant.")
        transactions._execute_owned_transaction("BEGIN")


def rollback_sqlite_read_snapshot(connection: sqlite3.Connection, *, transactions=None) -> None:
    """End one explicit read snapshot with a confirmed rollback."""

    rollback_active_transaction(connection, transactions=transactions)


def sqlite_transaction_utc_timestamp(connection: sqlite3.Connection) -> str:
    """Read SQLite UTC only while the caller's transaction remains active."""

    if not connection.in_transaction:
        raise TransactionError("SQLite transaction clock requires an active transaction.")
    row = connection.execute(
        "SELECT strftime('%Y-%m-%dT%H:%M:%SZ', 'now') AS transaction_now"
    ).fetchone()
    value = None if row is None else row["transaction_now"]
    if type(value) is not str:
        raise TransactionError("SQLite transaction clock is unavailable.")
    return value


@contextmanager
def _admitted_writer(transactions, *, defer_unstarted, entry_clock=None):
    """Defer only contention proven to have occurred before writer admission."""
    with ExitStack() as lifetime:
        try:
            with (
                defer_unstarted_write(transactions._connection)
                if defer_unstarted
                else nullcontext()
            ):
                transactions._pending_entry_clock = entry_clock
                try:
                    scope = lifetime.enter_context(
                        transactions.transaction(defer_unstarted=defer_unstarted)
                    )
                finally:
                    transactions._pending_entry_clock = None
        except SQLiteWriteAdmissionBusy as error:
            raise translate_writer_refusal(transactions, error.__cause__) from error
        except SQLiteWriterAdmissionTimeout as error:
            if getattr(transactions, "_unstarted_refusal", None) is not error:
                raise
            raise translate_writer_refusal(transactions, error) from error
        try:
            yield scope
        except TransactionAdmissionBusy as error:
            raise TransactionError("Transaction body failed after admission.") from error


@contextmanager
def sqlite_observation_phase(session, acquire, confirm, *, writer=False, defer_unstarted=False):
    """Acquire once in a fresh owned phase and run its owner's confirmation.

    Acquisition is a trusted adapter participant returning (admission, facts).
    A serialized writer confirms admission in its own transaction. Ordinary
    reads own one snapshot; explicit confirmation observes after its cleanup.
    Neither callback may be supplied by a feature plugin or public request.
    """
    from branespace.data_layer.common.transactions.admission import (
        native_visit_observation,
        native_visit_reader,
        retained_writer_confirmation,
    )
    from branespace.data_layer.common.transactions.admission_rows import visit_clock_program
    from branespace.data_layer.common.transactions.phase import (
        StorageObservationPhase,
        _read_acquisition_scope,
        require_observation,
    )
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    connection, transactions = session._connection, session.transactions
    if (
        type(native_sqlite_connection(connection)) is not sqlite3.Connection
        or transactions._connection is not connection
        or transactions._phase_guard is None
        or not transactions._phase_guard_active
        or transactions._storage_phase is not None
        or connection.in_transaction
        or type(writer) is not bool
        or type(defer_unstarted) is not bool
        or (defer_unstarted and not writer)
        or not callable(acquire)
        or (writer or confirm is not None)
        and not callable(confirm)
    ):
        raise TransactionScopeError("Storage observation requires a fresh owned phase.")
    session._require_read_participants()
    expected = dict(
        identity=session._expected_identity,
        revision=session._expected_revision,
        history=session._expected_history,
    )

    def witness():
        if (
            session.transactions is not transactions
            or session._connection is not connection
            or transactions._connection is not connection
            or transactions._scope is not scope
            or not connection.in_transaction
        ):
            raise TransactionScopeError("Storage observation lost its SQLite owner.")
        return transactions.mutation_witness()

    def confirmed(observation):
        result = confirm(observation.cursor)
        require_observation(result, **expected)
        if result.cursor.sequence < observation.cursor.sequence:
            raise TransactionScopeError("Committed storage observation moved backwards.")

    phase = None
    if not writer and session._idle_proof is not None:
        session._idle_proof.begin_snapshot()
    try:
        entry_clock = (
            visit_clock_program(session)
            if writer and native_visit_reader(acquire, session)
            else None
        )
        boundary = (
            _admitted_writer(transactions, defer_unstarted=defer_unstarted, entry_clock=entry_clock)
            if writer
            else sqlite_read_snapshot(connection, transactions=transactions)
        )
        with boundary as scope:
            initial = witness()
            with _read_acquisition_scope(
                session,
                scope=scope,
                witness=witness,
                initial=initial,
                active=lambda: connection.in_transaction,
            ):
                observation, facts = acquire(scope)
                require_observation(observation, **expected)
                if witness() != initial:
                    raise TransactionScopeError("Storage acquisition changed its own observation.")
            phase = StorageObservationPhase(
                session=session,
                scope=scope,
                observation=observation,
                observe=witness,
                active=lambda: connection.in_transaction,
                _acquired_witness=initial,
            )
            phase._entry_visit = native_visit_observation(acquire, session, observation)
            if writer and phase._entry_visit is observation:
                phase._receipt_reader = acquire.__self__
            interval = getattr(transactions, "_prompt_write_interval", None)
            if (
                writer
                and phase._entry_visit is observation
                and interval is not None
                and interval.entry_pending
            ):
                interval.accept_admission_clock(observation.visit_clock)
            transactions._storage_phase = phase
            session._preparation_snapshot_active = not writer
            try:
                yield scope, facts
                session._require_read_participants()
                phase.finish()
                if writer:
                    # The owner selects confirmation. Rejection still aborts
                    # its unpublished local changes under writer exclusion.
                    if not retained_writer_confirmation(phase, confirm):
                        confirmed(observation)
                    # Confirmation is read-only with respect to this writer,
                    # including writes rolled back to a callback savepoint.
                    session._require_read_participants()
                    phase.finish()
            finally:
                session._preparation_snapshot_active = False
                transactions._storage_phase = None
                phase.close()
        if not writer and confirm is not None:
            # The owned snapshot has ended before fresh committed confirmation.
            confirmed(observation)
    except BaseException as error:
        if session._idle_proof is not None:
            session._idle_proof.fail(error)
        raise
    else:
        if not writer and session._idle_proof is not None:
            session._idle_proof.settle_snapshot()


__all__: tuple[str, ...] = ()
