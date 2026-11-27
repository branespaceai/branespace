"""Private fixed refresh transports with exact owner-certified writer settings."""

from contextlib import contextmanager
from threading import get_ident

from branespace.data_layer.common.transactions.phase import DeferredStorageSession
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.database.manager import DATABASE_BUSY_TIMEOUT_MS
from branespace.data_layer.sqlite.transactions.fixed_reads import resource_phase
from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.sqlite.transactions.write_queue import _queued_fixed_writer
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class _FixedRefreshUnitOfWork(SQLiteUnitOfWork):
    def __init__(self, connection, *, filename, timeout_ms):
        super().__init__(connection)
        self._fixed_filename, self._fixed_timeout = filename, timeout_ms
        self._timeout_permit = None
        self._timeout_current = timeout_ms

    def _allow_phase_pragma(self, first, second):
        permitted = first == "busy_timeout" and second == self._timeout_permit
        self._timeout_permit = None
        return permitted and second is not None

    def _set_queue_timeout(self, milliseconds):
        if (
            not self._phase_guard_active
            or self._phase_guard_thread != get_ident()
            or type(milliseconds) is not int
            or not 0 <= milliseconds <= self._fixed_timeout
        ):
            raise TransactionScopeError("Fixed writer timeout lost its owned profile.")
        if milliseconds == self._timeout_current:
            return
        self._timeout_permit = str(milliseconds)
        try:
            self._connection.execute(f"PRAGMA busy_timeout = {milliseconds}").close()
            self._timeout_current = milliseconds
        finally:
            self._timeout_permit = None

    def _writer_queue(self, *, defer_unstarted=False):
        if self._timeout_current != self._fixed_timeout:
            raise TransactionScopeError("Fixed writer timeout did not settle.")
        return _queued_fixed_writer(
            self._connection,
            filename=self._fixed_filename,
            timeout_ms=self._fixed_timeout,
            set_timeout=self._set_queue_timeout,
            defer_unstarted=defer_unstarted,
        )

    def retire(self):
        return super().retire() and self._timeout_current == self._fixed_timeout


@contextmanager
def refresh_session(provider, *, readonly=False, wait_for_locks=True):
    if readonly and provider.expected_history is None:
        # A generic provider has not captured a history. Preserve its existing
        # full snapshot path; this factory must never adopt history implicitly.
        with provider.phase_session(readonly=True, wait_for_locks=wait_for_locks) as owner:
            owner.restrict_to_oauth_refresh()
            yield owner
        return
    if readonly:
        with resource_phase(provider, expected_history=provider.expected_history) as owner:
            owner.restrict_to_oauth_refresh()
            yield owner
        return
    with _writer_session(provider, wait_for_locks=wait_for_locks) as owner:
        owner.restrict_to_oauth_refresh()
        yield owner


@contextmanager
def resource_write_phase(provider, *, expected_history, wait_for_locks=True):
    """Concrete typed resource commands share the certified host writer profile."""
    from branespace.data_layer.common.authorization_journal.phase.ownership import pinned_provider

    selected = pinned_provider(provider, expected_history)
    with _writer_session(selected, wait_for_locks=wait_for_locks) as owner:
        owner.restrict_to_oauth_resource()
        yield owner


@contextmanager
def _writer_session(provider, *, wait_for_locks):
    history, revision = provider.expected_history, provider.expected_revision
    identity = provider.expected_identity or (
        revision.identity if revision is not None else history.identity
    )
    connections = provider.connection_owner
    owned = connections is None
    if owned:
        connections = SQLiteConnectionOwner(
            provider.path,
            expected_identity=identity,
            expected_revision=revision,
            expected_history=history,
        )
    connections.require_binding(
        provider.path,
        expected_identity=identity,
        expected_revision=revision,
        expected_history=history,
    )
    proof, retirement = provider._no_work_proof.lease(readonly=False), []
    try:
        with connections._closed_write_connection(
            wait_for_locks=wait_for_locks,
            retirement=retirement,
        ) as connection:
            transactions = _FixedRefreshUnitOfWork(
                connection,
                filename=connections._binding()[0],
                timeout_ms=DATABASE_BUSY_TIMEOUT_MS if wait_for_locks else 0,
            )
            transactions._install_phase_guard()
            session = SQLiteConversationSession(
                connection,
                identity,
                revision,
                expected_history=history,
                idle_proof=proof,
                transactions=transactions,
            )
            retirement.append(transactions)
            owner = DeferredStorageSession(session)
            try:
                yield owner
            finally:
                owner.close()
                transactions._close_phase_guard()
    except BaseException:
        proof.fail()
        raise
    else:
        proof.finish_session(clean=True)
    finally:
        if owned:
            connections.close()
