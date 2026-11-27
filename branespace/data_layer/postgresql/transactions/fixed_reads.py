"""Private fixed host reads own one statement or one coherent native snapshot."""

from contextlib import contextmanager
from threading import get_ident

from psycopg.pq import TransactionStatus

from branespace.data_layer.common.transactions.admission import read_history_pin
from branespace.data_layer.common.transactions.fact_retention import retain_session_facts
from branespace.data_layer.common.transactions.phase import DeferredStorageSession
from branespace.data_layer.postgresql.agents.composition.session import (
    PostgreSQLConversationSession,
)
from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLCleanupReceipt,
    PostgreSQLConnectionOwner,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import postgresql_read_snapshot
from branespace.kernel.domain.substrate.storage import CoreStoreIdentity
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class _ResourceSession(PostgreSQLConversationSession):
    """The private fixed acquisition never yields this session or a native handle."""


def require_statement_context(session, *, phase=None):
    if (
        type(session) is not _ResourceSession
        or not session._connection.autocommit
        or session._connection.info.transaction_status != TransactionStatus.IDLE
        or session.transactions._scope is not None
        or session.transactions._read_token is not None
        or session.transactions._storage_phase is not phase
    ):
        raise TransactionScopeError("Fixed PostgreSQL resource statement lost its native context.")
    session._require_read_participants()


@contextmanager
def read_boundary(session):
    require_statement_context(session)
    yield
    require_statement_context(session)


@contextmanager
def currentness_snapshot(session, components):
    """One closed SELECT program; no callback or native handle leaves this owner.

    The generic observation guard inspects transaction identity and local DML
    around arbitrary callbacks. Here the adapter issues only its fixed reads,
    so its private snapshot owner supplies the witness without repeated SQL.
    """
    from branespace.data_layer.common.transactions.fact_readers import _current_clock

    require_statement_context(session)
    transactions, connection = session.transactions, session._connection
    thread, token = get_ident(), object()

    def witness():
        if (
            session.transactions is not transactions
            or session._connection is not connection
            or transactions._connection is not connection
            or get_ident() != thread
            or transactions._scope is not None
            or transactions._uncertain
            or transactions._observation_retired
            or not connection.autocommit
            or connection.info.transaction_status != TransactionStatus.INTRANS
        ):
            raise TransactionScopeError("Fixed PostgreSQL facts lost their owned snapshot.")
        return token

    transactions.observations.clear()
    try:
        with postgresql_read_snapshot(connection, transactions=transactions):
            witness()
            observation, clock = _current_clock(session, components, eligible=True)
            yield observation, clock, witness
            witness()
        require_statement_context(session)
    except BaseException:
        transactions._retire_observation()
        raise
    finally:
        transactions.observations.clear()


@retain_session_facts("postgresql", readonly=True)
@contextmanager
def resource_phase(provider, *, expected_history, namespace_pin=None):
    history = read_history_pin(provider.expected_history, expected_history)
    revision = provider.expected_revision
    identity = revision.identity if revision is not None else history.identity
    if type(identity) is not CoreStoreIdentity or (
        history.identity != identity or identity.store_id != provider.expected_store_id
    ):
        raise TransactionScopeError("Fixed resource reads require captured selected identity.")
    connection_owner = provider.connection_owner
    owned = connection_owner is None
    if owned:
        connection_owner = PostgreSQLConnectionOwner(
            provider.destination,
            expected_revision=revision,
            expected_history=provider.expected_history,
        )
    connection_owner.require_selection(provider.destination, revision, provider.expected_history)
    proof = provider._no_work_proof.lease(readonly=True)
    receipt = PostgreSQLCleanupReceipt()
    try:
        with connection_owner._closed_read_connection(cleanup_receipt=receipt) as connection:
            session = _ResourceSession(
                connection,
                provider.expected_store_id,
                expected_revision=revision,
                expected_history=history,
                idle_proof=proof,
                namespace_pin=namespace_pin,
            )
            receipt.retirement = session.transactions.retire
            session._fact_cleanup_receipt = receipt
            owner = DeferredStorageSession(session)
            try:
                yield owner
            finally:
                owner.close()
    except BaseException:
        proof.fail()
        raise
    else:
        proof.finish_session(clean=receipt.confirmed)
    finally:
        if owned:
            connection_owner.close()


def observe_preparation_current(reader, *, cursor=None, frontier_runtime_only=None):
    """A closed admission statement on an independent reserved confirmation lease."""
    from branespace.data_layer.common.transactions.admission import (
        current_confirmation_inputs,
        require_current_confirmation,
    )
    from branespace.data_layer.postgresql.extensions.preparation_changes import (
        PostgreSQLProfilePreparationChangeReader,
    )
    from branespace.data_layer.postgresql.runtime.history import _read_current_admission
    from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
    from branespace.kernel.domain.extensions.preparation_changes import (
        ProfilePreparationChangesUnavailable,
    )

    if type(reader) is not PostgreSQLProfilePreparationChangeReader:
        raise ProfilePreparationChangesUnavailable("profile_preparation_changes_unavailable")
    with reader._lock:
        try:
            owner = reader._connection_owner
            if reader._closed or reader._connection is not None or owner is None:
                raise ValueError
            inputs = current_confirmation_inputs(reader, cursor=cursor)
            owner.require_selection(
                reader._destination, reader._expected_revision, reader._expected_history
            )
            receipt = PostgreSQLCleanupReceipt()
            with owner._closed_read_connection(
                cleanup_receipt=receipt, confirmation=True
            ) as connection:
                reader._connection = connection
                transactions = PostgreSQLUnitOfWork(connection)
                receipt.retirement = transactions.retire
                try:
                    _require_preparation_statement(connection)
                    if frontier_runtime_only is None:
                        observation = _read_current_admission(connection, **inputs)
                    else:
                        from branespace.data_layer.common.transactions.admission_rows import (
                            read_current_preparation_frontier,
                        )

                        observation, changes = read_current_preparation_frontier(
                            connection,
                            dialect="postgresql",
                            runtime_only=frontier_runtime_only,
                            **inputs,
                        )
                    require_current_confirmation(
                        observation,
                        **(inputs if frontier_runtime_only is None else dict(inputs, cursor=None)),
                    )
                    if reader._closed or reader._connection is not connection:
                        raise ValueError
                    _require_preparation_statement(connection)
                finally:
                    reader._connection = None
            if not receipt.confirmed:
                raise TransactionScopeError("Preparation observation cleanup is unconfirmed.")
            return observation if frontier_runtime_only is None else changes
        except Exception:
            raise ProfilePreparationChangesUnavailable(
                "profile_preparation_changes_unavailable"
            ) from None


def _require_preparation_statement(connection):
    if not connection.autocommit or connection.info.transaction_status != TransactionStatus.IDLE:
        raise TransactionScopeError("Fixed preparation statement lost its native context.")
