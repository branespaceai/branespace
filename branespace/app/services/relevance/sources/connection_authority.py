"""Captured Core connection custody for relevance readiness and query handlers."""

from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .storage import relevance_source_storage, runtime_relevance_storage_binding


def bind_relevance_connection(mounted_runtime, home, *, expected_digest, require_authority):
    """Return the mounted provider and its exact credential-record validator.

    Unbound runtime fixtures retain their explicit legacy composition. A mounted
    selected runtime never resolves a replacement database from the home path.
    """
    provider, history = runtime_relevance_storage_binding(mounted_runtime, home)
    if provider is None or expected_digest is None:
        return provider, None
    with (
        relevance_source_storage(
            provider=provider, readonly=True, expected_history=history
        ) as source,
        source.snapshot(),
    ):
        history, principal = source.history, source.principal

    def require_current(record):
        if require_authority() is not True or connection_binding_digest(record) != expected_digest:
            raise CoreStorageUnavailable("Relevance connection binding changed.")
        with (
            relevance_source_storage(
                provider=provider, readonly=True, expected_history=history
            ) as source,
            source.snapshot(),
        ):
            current, _ = source.session.connections.get_active_with_event_revision(
                record.connection_id
            )
            default = source.session.connections.get_global_default(record.connection_type_id)
            if (
                source.principal != principal
                or current != record
                or default is None
                or default.connection_id != record.connection_id
            ):
                raise CoreStorageUnavailable("Relevance connection authority changed.")

    return provider, require_current
