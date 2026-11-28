"""Opted-in evidence that a bounded host write could not start any change."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from branespace.data_layer.sqlite.transactions.write_queue import SQLiteWriterAdmissionTimeout
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

_CONTENTION_CODES = frozenset(
    getattr(sqlite3, name)
    for name in (
        "SQLITE_BUSY",
        "SQLITE_BUSY_RECOVERY",
        "SQLITE_BUSY_SNAPSHOT",
        "SQLITE_BUSY_TIMEOUT",
        "SQLITE_LOCKED",
        "SQLITE_LOCKED_SHAREDCACHE",
        "SQLITE_LOCKED_VTAB",
    )
    if hasattr(sqlite3, name)
)


class SQLiteWriteAdmissionBusy(RuntimeError):
    """A host-only admission body changed nothing before SQLite contention."""


def translate_writer_refusal(transactions, original):
    refusal = TransactionAdmissionBusy("Core write admission is busy.")
    if original is not None and getattr(transactions, "_unstarted_refusal", None) is original:
        transactions._unstarted_refusal = refusal
        proof = getattr(getattr(transactions, "_prompt_session", None), "_idle_proof", None)
        if proof is not None:
            proof.unstarted(refusal, previous=original)
    return refusal


def unchanged_contention(connection, error, initial_changes):
    code = getattr(error, "sqlite_errorcode", None)
    return (
        (
            type(error) is SQLiteWriterAdmissionTimeout
            or (
                type(error) is sqlite3.OperationalError
                and type(code) is int
                and code in _CONTENTION_CODES
            )
        )
        and not connection.in_transaction
        and connection.total_changes == initial_changes
    )


@contextmanager
def defer_unstarted_write(connection: sqlite3.Connection) -> Iterator[None]:
    """Classify contention only around host admission with no external effects.

    Callers must confine this body to database admission. An already active
    transaction, any changed row, a failed rollback, or another SQLite error
    preserves the original failure rather than asserting safe deferral.
    """

    started_in_transaction = connection.in_transaction
    initial_changes = connection.total_changes
    try:
        yield
    except sqlite3.OperationalError as error:
        if not started_in_transaction and unchanged_contention(connection, error, initial_changes):
            raise SQLiteWriteAdmissionBusy("database write admission is busy") from error
        raise
