"""Private callback-free host acquisitions with statement snapshot visibility."""

import sqlite3
from contextlib import contextmanager

from branespace.data_layer.common.transactions.admission import read_history_pin
from branespace.data_layer.common.transactions.fact_retention import retain_session_facts
from branespace.data_layer.common.transactions.phase import DeferredStorageSession
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
from branespace.kernel.domain.substrate.storage import CoreStoreIdentity
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class _ResourceSession(SQLiteConversationSession):
    """Never released to a caller; only fixed host readers use this subtype."""


def require_statement_context(session, *, phase=None):
    if (
        type(session) is not _ResourceSession
        or session._connection.in_transaction
        or session._connection.isolation_level is not None
        or session._connection.autocommit != sqlite3.LEGACY_TRANSACTION_CONTROL
        or session.transactions._scope is not None
        or session.transactions._read_token is not None
        or session.transactions._storage_phase is not phase
    ):
        raise TransactionScopeError("Fixed SQLite resource statement lost its native context.")
    session._require_read_participants()


@contextmanager
def read_boundary(session):
    require_statement_context(session)
    yield
    require_statement_context(session)


def prepare_currentness_snapshot(session):
    """Promote this private idle reader to the ordinary native phase guard.

    Its physical transport was opened read-only with statement caching disabled.
    The unit owns BEGIN/ROLLBACK; the immutable statement guard is replaced only
    here, before a cold fixed acquisition, and retired before pool return.
    """
    require_statement_context(session)
    session.transactions._install_phase_guard()


@retain_session_facts("sqlite", readonly=True)
@contextmanager
def resource_phase(provider, *, expected_history):
    history = read_history_pin(provider.expected_history, expected_history)
    revision = provider.expected_revision
    identity = provider.expected_identity or (
        revision.identity if revision is not None else history.identity
    )
    if type(identity) is not CoreStoreIdentity or history.identity != identity:
        raise TransactionScopeError("Fixed resource reads require captured selected identity.")
    connection_owner = provider.connection_owner
    owned = connection_owner is None
    if owned:
        connection_owner = SQLiteConnectionOwner(
            provider.path,
            expected_identity=identity,
            expected_revision=revision,
            expected_history=history,
        )
    connection_owner.require_binding(
        provider.path,
        expected_identity=identity,
        expected_revision=revision,
        expected_history=history,
    )
    proof = provider._no_work_proof.lease(readonly=True)
    retirement = []
    try:
        with connection_owner._closed_read_connection(retirement=retirement) as connection:
            session = _ResourceSession(
                connection,
                identity,
                revision,
                expected_history=history,
                idle_proof=proof,
            )
            retirement.append(session.transactions)
            owner = DeferredStorageSession(session)
            try:
                yield owner
            finally:
                owner.close()
    except BaseException:
        proof.fail()
        raise
    else:
        proof.finish_session(clean=True)
    finally:
        if owned:
            connection_owner.close()


def observe_preparation_current(reader, *, cursor=None, frontier_runtime_only=None):
    """One committed statement, on the reserved independent confirmation borrower."""
    from branespace.data_layer.common.transactions.phase import require_observation
    from branespace.data_layer.sqlite.runtime.history import _read_current_admission
    from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
        SQLiteProfilePreparationChangeReader,
        _database_identity,
        _read_parameters,
    )
    from branespace.kernel.domain.extensions.preparation_changes import (
        ProfilePreparationChangesUnavailable,
    )

    if type(reader) is not SQLiteProfilePreparationChangeReader:
        raise ProfilePreparationChangesUnavailable("profile_preparation_changes_unavailable")
    with reader._lock:
        try:
            owner = reader._connection_owner
            expected = reader._expected_identity
            if expected is None and reader._expected_revision is not None:
                expected = reader._expected_revision.identity
            if expected is None and reader._expected_history is not None:
                expected = reader._expected_history.identity
            if reader._closed or owner is None:
                raise ValueError
            path, identity = _read_parameters(reader._path, cursor, 512, True)
            if reader._identity is not None and reader._identity != (path, identity):
                raise ValueError
            owner.require_binding(
                reader._path,
                expected_identity=reader._expected_identity,
                expected_revision=reader._expected_revision,
                expected_history=reader._expected_history,
            )
            with owner._closed_read_connection(retirement=(), confirmation=True) as connection:
                _require_preparation_statement(connection)
                inputs = dict(
                    expected_identity=expected,
                    expected_revision=reader._expected_revision,
                    expected_history=reader._expected_history,
                    cursor=cursor,
                )
                if frontier_runtime_only is None:
                    observation = _read_current_admission(connection, **inputs)
                else:
                    from branespace.data_layer.common.transactions.admission_rows import (
                        read_current_preparation_frontier,
                    )

                    observation, changes = read_current_preparation_frontier(
                        connection,
                        dialect="sqlite",
                        runtime_only=frontier_runtime_only,
                        **inputs,
                    )
                if expected is not None:
                    require_observation(
                        observation,
                        identity=expected,
                        revision=reader._expected_revision,
                        history=reader._expected_history,
                    )
                if (
                    frontier_runtime_only is None
                    and cursor is not None
                    and (
                        observation.cursor.sequence < cursor.sequence
                        or (observation.cursor.store_id, observation.cursor.history_id)
                        != (cursor.store_id, cursor.history_id)
                    )
                ):
                    raise ValueError
                if reader._closed or _database_identity(path) != identity:
                    raise ValueError
                _require_preparation_statement(connection)
            # Native read cleanup must succeed before either result or cursor
            # identity is released; failed/reset borrowers never publish a pulse.
            reader._identity = (path, identity)
            return observation if frontier_runtime_only is None else changes
        except Exception:
            raise ProfilePreparationChangesUnavailable(
                "profile_preparation_changes_unavailable"
            ) from None


def _require_preparation_statement(connection):
    if (
        connection.in_transaction
        or connection.isolation_level is not None
        or connection.autocommit != sqlite3.LEGACY_TRANSACTION_CONTROL
    ):
        raise TransactionScopeError("Fixed preparation statement lost its native context.")
