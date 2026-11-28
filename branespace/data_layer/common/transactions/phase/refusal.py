"""Settle a native pre-body refusal after its public borrower releases the transport."""

from contextlib import contextmanager

from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommittedCleanupError,
    TransactionError,
    TransactionOutcomeUnknownError,
)


class _WriterRefusal:
    def __init__(self, manager_type):
        self.manager_type = manager_type
        self.error = None

    @contextmanager
    def guard(self, session):
        manager, connection = session.transactions, session._connection
        try:
            yield
        except TransactionAdmissionBusy as error:
            if (
                type(error) is not TransactionAdmissionBusy
                or type(manager) is not self.manager_type
                or session.transactions is not manager
                or session._connection is not connection
                or manager._connection is not connection
                or getattr(manager, "_unstarted_refusal", None) is not error
                or manager._scope is not None
                or manager._uncertain
                or manager._write_generation != 0
            ):
                raise TransactionError("Storage borrower did not prove a refused write.") from error
            manager._unstarted_refusal = None
            self.error = error


@contextmanager
def confirmed_writer_refusal(cleanup, manager_type):
    """Let only the original, unused writer's refusal leave through a verified close."""
    refusal = _WriterRefusal(manager_type)
    try:
        yield refusal
    except BaseException as error:
        if refusal.error is not None:
            cleanup.confirmed = False
            if isinstance(error, Exception) and not isinstance(
                error, (TransactionOutcomeUnknownError, TransactionCommittedCleanupError)
            ):
                raise TransactionOutcomeUnknownError("Writer cleanup is unconfirmed.") from error
        raise
    if refusal.error is not None:
        if cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError(
                "Writer cleanup is unconfirmed."
            ) from refusal.error
        raise refusal.error
