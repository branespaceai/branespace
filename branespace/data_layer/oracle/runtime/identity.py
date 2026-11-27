"""Canonical store identity, distinct from schema installation and startup admission."""

from branespace.data_layer.oracle.database.statements import execute, rows
from branespace.data_layer.oracle.substrate.branes import OracleBraneStore
from branespace.data_layer.oracle.substrate.events import OracleEventStore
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
        headers = rows(connection, "SELECT * FROM core_storage_identity FETCH FIRST 2 ROWS ONLY")
        events = OracleEventStore(connection, transactions)
        confirmations = events.list_events_by_type(
            event_types=(CORE_STORE_INITIALIZED_EVENT,), limit=2
        )
        identity, source_event_id = _identity_from_headers(
            headers, confirmations, expected_store_id=expected_store_id
        )
        brane = OracleBraneStore(connection, transactions).get_brane(identity.store_id)
        creation = None if brane is None else events.get_event(brane.source_event_id)
        return _identity_from_facts(identity, source_event_id, confirmations[0], brane, creation)


def _identity_from_headers(headers, confirmations, *, expected_store_id=None):
    """Validate the bounded raw header and canonical confirmation cardinalities."""
    if len(headers) != 1 or len(confirmations) != 1 or headers[0]["singleton"] != 1:
        raise CoreStorageUnavailable("Oracle canonical namespace identity is unavailable.")
    header = dict(headers[0])
    header.pop("singleton")
    source_event_id = header.pop("source_event_id")
    identity = CoreStoreIdentity(**header)
    if expected_store_id is not None and identity.store_id != expected_store_id:
        raise CoreStorageUnavailable("Oracle namespace identity differs from its binding.")
    return identity, source_event_id


def _identity_from_facts(identity, source_event_id, event, brane, creation):
    """The existing provenance checks, with no SQL, schema or admission decision."""
    try:
        require_brane_fact(brane, creation, brane_type=CORE_STORE_BRANE_TYPE)
    except ValueError, TypeError:
        raise CoreStorageUnavailable("Oracle namespace provenance is invalid.") from None
    if (
        event.id != source_event_id
        or event.source != CORE_STORE_EVENT_SOURCE
        or event.actor_id != "local.node.operator"
        or event.payload != identity.to_payload()
        or creation.actor_id != "local.node.operator"
        or creation.sequence >= event.sequence
    ):
        raise CoreStorageUnavailable("Oracle namespace confirmation contradicts its receipt.")
    return identity


def publish_initial_identity(connection, transactions, identity, *, scope):
    """Settle an exact identity within the caller's writer; perform no DDL or admission.

    The future bootstrap owner must install/verify its complete schema before
    calling this participant. Tests currently install the partial Oracle schema.
    """
    transactions.require_active_for_connection(scope, connection=connection)
    if type(identity) is not CoreStoreIdentity:
        raise CoreStorageUnavailable("Oracle initialization identity is invalid.")
    events = OracleEventStore(connection, transactions)
    if events.head_sequence() != 0:
        actual = inspect_core_identity(
            connection, transactions, expected_store_id=identity.store_id
        )
        if actual != identity:
            raise CoreStorageUnavailable("Oracle initialization identity differs.")
        return actual
    if rows(connection, "SELECT singleton FROM core_storage_identity FETCH FIRST 1 ROW ONLY"):
        raise CoreStorageUnavailable("Oracle initialization projection lacks canonical history.")
    with transactions.savepoint():
        publish_storage_identity(
            identity,
            branes=OracleBraneStore(connection, transactions),
            events=events,
            transactions=transactions,
            scope=scope,
        )
        confirmation = events.list_events_by_type(
            event_types=(CORE_STORE_INITIALIZED_EVENT,), limit=2
        )
        if len(confirmation) != 1:
            raise CoreStorageUnavailable("Oracle initialization confirmation is unavailable.")
        execute(
            connection,
            "INSERT INTO core_storage_identity "
            "(singleton, store_id, history_id, initialization_id, bootstrap_digest, source_event_id) "
            "VALUES (1, :store_id, :history_id, :initialization_id, :bootstrap_digest, :source_event_id)",
            {**identity.to_payload(), "source_event_id": confirmation[0].id},
        )
        from branespace.data_layer.common.transactions.schema_current.maintenance import complete

        complete(
            connection,
            dialect="oracle",
            identity=identity,
            source_event_id=confirmation[0].id,
            transactions=transactions,
            scope=scope,
        )
        return inspect_core_identity(connection, transactions, expected_store_id=identity.store_id)
