"""Canonical store identity, distinct from schema installation and startup admission."""

from branespace.data_layer.sqlserver.database.statements import execute, rows
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
from branespace.kernel.domain.substrate.storage import (
    CORE_STORE_BRANE_TYPE,
    CORE_STORE_EVENT_SOURCE,
    CORE_STORE_INITIALIZED_EVENT,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.services.branes.identity_facts import require_brane_fact
from branespace.kernel.services.runtime.storage_identity import publish_storage_identity


def inspect_core_identity(connection, transactions, *, expected_store_id=None):
    """Read the exact projection, confirmation and graph in one coherent snapshot."""
    with transactions.coherent_read():
        headers = rows(connection, "SELECT TOP (2) * FROM core_storage_identity ")
        events = SQLServerEventStore(connection, transactions)
        confirmations = events.list_events_by_type(
            event_types=(CORE_STORE_INITIALIZED_EVENT,), limit=2
        )
        if len(headers) != 1 or len(confirmations) != 1 or headers[0]["singleton"] != 1:
            raise CoreStorageUnavailable("SQLServer canonical namespace identity is unavailable.")
        header = dict(headers[0])
        header.pop("singleton")
        source_event_id = header.pop("source_event_id")
        identity = CoreStoreIdentity(**header)
        if expected_store_id is not None and identity.store_id != expected_store_id:
            raise CoreStorageUnavailable("SQLServer namespace identity differs from its binding.")
        event = confirmations[0]
        brane = SQLServerBraneStore(connection, transactions).get_brane(identity.store_id)
        creation = None if brane is None else events.get_event(brane.source_event_id)
        try:
            require_brane_fact(brane, creation, brane_type=CORE_STORE_BRANE_TYPE)
        except ValueError, TypeError:
            raise CoreStorageUnavailable("SQLServer namespace provenance is invalid.") from None
        if (
            event.id != source_event_id
            or event.source != CORE_STORE_EVENT_SOURCE
            or event.actor_id != "local.node.operator"
            or event.payload != identity.to_payload()
            or creation.actor_id != "local.node.operator"
            or creation.sequence >= event.sequence
        ):
            raise CoreStorageUnavailable(
                "SQLServer namespace confirmation contradicts its receipt."
            )
        return identity


def publish_initial_identity(connection, transactions, identity, *, scope):
    """Settle an exact identity within the caller's writer; perform no DDL or admission.

    The future bootstrap owner must install/verify its complete schema before
    calling this participant. Tests currently install the partial SQLServer schema.
    """
    transactions.require_active_for_connection(scope, connection=connection)
    if type(identity) is not CoreStoreIdentity:
        raise CoreStorageUnavailable("SQLServer initialization identity is invalid.")
    events = SQLServerEventStore(connection, transactions)
    if events.head_sequence() != 0:
        actual = inspect_core_identity(
            connection, transactions, expected_store_id=identity.store_id
        )
        if actual != identity:
            raise CoreStorageUnavailable("SQLServer initialization identity differs.")
        return actual
    if rows(connection, "SELECT TOP (1) singleton FROM core_storage_identity "):
        raise CoreStorageUnavailable("SQLServer initialization projection lacks canonical history.")
    with transactions.savepoint():
        publish_storage_identity(
            identity,
            branes=SQLServerBraneStore(connection, transactions),
            events=events,
            transactions=transactions,
            scope=scope,
        )
        confirmation = events.list_events_by_type(
            event_types=(CORE_STORE_INITIALIZED_EVENT,), limit=2
        )
        if len(confirmation) != 1:
            raise CoreStorageUnavailable("SQLServer initialization confirmation is unavailable.")
        execute(
            connection,
            (
                "INSERT INTO core_storage_identity (singleton, store_id, history_id, "
                "initialization_id, bootstrap_digest, source_event_id) VALUES (1, "
                "%(store_id)s, %(history_id)s, %(initialization_id)s, %(bootstrap_digest)s, "
                "%(source_event_id)s)"
            ),
            {**identity.to_payload(), "source_event_id": confirmation[0].id},
        )
        from branespace.data_layer.common.transactions.schema_current.maintenance import complete

        complete(
            connection,
            dialect="sqlserver",
            identity=identity,
            source_event_id=confirmation[0].id,
            transactions=transactions,
            scope=scope,
        )
        return inspect_core_identity(connection, transactions, expected_store_id=identity.store_id)
