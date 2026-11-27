"""Fixed PostgreSQL OAuth owners with admission checked in their first query."""

from contextlib import contextmanager

from branespace.data_layer.common.authorization_journal.phase.acquisition import (
    ClosedRefreshConfirmationReader,
)
from branespace.data_layer.common.authorization_journal.phase.components import components
from branespace.data_layer.common.transactions.phase import DeferredStorageSession
from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLCleanupReceipt,
    RefreshNamespacePin,
    runtime_connection,
)
from branespace.data_layer.postgresql.extensions.preparation_changes import (
    PostgreSQLProfilePreparationChangeReader,
    PostgreSQLProfilePreparationSessionReader,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import postgresql_read_snapshot
from branespace.kernel.domain.substrate.storage import CoreStoreIdentity
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def refresh_components(pin):
    return components(dialect="postgresql", namespace_pin=pin)


@contextmanager
def refresh_session(provider, *, readonly=False, wait_for_locks=True):
    from .session import PostgreSQLConversationSession

    if readonly and provider.expected_history is not None:
        from branespace.data_layer.postgresql.transactions.fixed_reads import resource_phase

        pin = RefreshNamespacePin(provider.destination.database, provider.destination.namespace)
        with resource_phase(
            provider, expected_history=provider.expected_history, namespace_pin=pin
        ) as owner:
            owner.restrict_to_oauth_refresh()
            yield owner
        return

    revision, history = provider.expected_revision, provider.expected_history
    identity = (
        revision.identity
        if revision is not None
        else history.identity
        if history is not None
        else None
    )
    if (
        type(identity) is not CoreStoreIdentity
        or identity.store_id != provider.expected_store_id
        or history is not None
        and history.identity != identity
    ):
        raise TransactionScopeError("Storage phase requires a previously captured identity.")
    proof = provider._no_work_proof.lease(readonly=readonly)
    cleanup = PostgreSQLCleanupReceipt()
    try:
        with runtime_connection(
            provider.destination,
            connection_owner=provider.connection_owner,
            expected_revision=provider.expected_revision,
            expected_history=provider.expected_history,
            refresh=True,
            readonly=readonly,
            wait_for_locks=wait_for_locks,
            cleanup_receipt=cleanup,
        ) as connection:
            pin = RefreshNamespacePin(provider.destination.database, provider.destination.namespace)
            session = PostgreSQLConversationSession(
                connection,
                provider.expected_store_id,
                expected_revision=revision,
                expected_history=history,
                idle_proof=proof,
                namespace_pin=pin,
            )
            cleanup.retirement = session.transactions.retire
            owner = DeferredStorageSession(session)
            owner.restrict_to_oauth_refresh()
            try:
                yield owner
            finally:
                owner.close()
    except BaseException:
        proof.fail()
        raise
    else:
        proof.finish_session(clean=cleanup.confirmed)


class _ConfirmationReader(PostgreSQLProfilePreparationChangeReader):
    @contextmanager
    def _snapshot(self):
        if self._closed:
            raise ValueError
        with runtime_connection(
            self._destination,
            readonly=True,
            refresh=True,
            connection_owner=self._connection_owner,
            expected_revision=self._expected_revision,
            expected_history=self._expected_history,
            confirmation=True,
        ) as connection:
            self._connection = connection
            try:
                with postgresql_read_snapshot(connection):
                    yield PostgreSQLProfilePreparationSessionReader(
                        connection,
                        self._expected_store_id,
                        is_snapshot_active=lambda: self._connection is connection,
                        expected_revision=self._expected_revision,
                        expected_history=self._expected_history,
                    )
            finally:
                self._connection = None


def confirmation_reader(provider):
    pin = RefreshNamespacePin(provider.destination.database, provider.destination.namespace)
    reader = _ConfirmationReader(
        provider.destination,
        provider.expected_store_id,
        expected_revision=provider.expected_revision,
        expected_history=provider.expected_history,
        connection_owner=provider.connection_owner,
    )
    return ClosedRefreshConfirmationReader(reader, namespace_pin=pin)
