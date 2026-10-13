"""Publish the canonical namespace identity after its exact schema is initialized."""

from branespace.kernel.domain.substrate.branes import BRANE_CREATED_EVENT_TYPE, BRANE_EVENT_SOURCE
from branespace.kernel.domain.substrate.storage import (
    CORE_STORE_BRANE_TYPE,
    CORE_STORE_EVENT_SOURCE,
    CORE_STORE_INITIALIZED_EVENT,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.branes import BraneStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


def publish_storage_identity(
    identity: CoreStoreIdentity,
    *,
    branes: BraneStore,
    events: EventAppender,
    transactions: ScopedTransactionManager,
    scope: TransactionScope,
) -> None:
    transactions.require_active(scope)
    created = events.append(
        event_type=BRANE_CREATED_EVENT_TYPE,
        source=BRANE_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload={"brane_id": identity.store_id, "brane_type": CORE_STORE_BRANE_TYPE},
    )
    branes.create_brane(
        brane_id=identity.store_id,
        brane_type=CORE_STORE_BRANE_TYPE,
        source_event_id=created.id,
    )
    events.append(
        event_type=CORE_STORE_INITIALIZED_EVENT,
        source=CORE_STORE_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload=identity.to_payload(),
    )
