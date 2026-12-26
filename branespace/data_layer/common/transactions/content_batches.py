"""Structured content acquisition inside the original read or write scope."""

from threading import get_ident

from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.domain.substrate.objects import (
    ObjectStoreIntegrityError,
    require_content_batch,
    require_content_set,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def selector_values(requests):
    return tuple(
        value
        for request in requests
        for value in (request.brane_id, request.schema_id, request.object_id.value)
    )


def require_aligned_rows(requests, records, ordinal):
    if len(records) != len(requests) or any(
        row[ordinal] != index for index, row in enumerate(records)
    ):
        raise ObjectStoreIntegrityError("Structured content batch differs from its selectors.")


def read_content_batch(store, requests, max_bytes, *, eager, acquire):
    """Acquire all rows natively, then recheck the owner before delivery."""
    (require_content_set if eager else require_content_batch)(requests, max_bytes)
    store._require_readable()
    transactions, connection, readable = (
        store._transactions,
        store._connection,
        store._require_readable,
    )
    token, phase, thread = transactions._read_token, transactions._storage_phase, get_ident()
    scope = transactions._scope
    if not eager and (
        scope is not None
        or token is None
        and phase is None
        or phase is not None
        and (type(phase) is not StorageObservationPhase or phase.scope is not None)
    ):
        return None
    if not requests:
        return () if eager else iter(())
    outcomes = acquire(connection, requests, max_bytes, eager=eager)

    if eager:
        # This fixed acquisition contains no caller callback. Return detached
        # facts only after the original coherent reader/writer is confirmed.
        if (
            store._transactions is not transactions
            or store._connection is not connection
            or transactions._read_token is not token
            or transactions._storage_phase is not phase
            or transactions._scope is not scope
            or get_ident() != thread
        ):
            raise TransactionScopeError("Structured content set lost its original owner.")
        readable()
        return tuple(outcomes)

    def consume():
        for index in range(len(outcomes)):
            if (
                store._transactions is not transactions
                or store._connection is not connection
                or store._require_readable is not readable
                or transactions._connection is not connection
                or transactions._read_token is not token
                or transactions._storage_phase is not phase
                or transactions._scope is not None
                or get_ident() != thread
            ):
                raise TransactionScopeError("Structured content batch lost its original snapshot.")
            readable()
            outcome, outcomes[index] = outcomes[index], None
            yield outcome

    return consume()
