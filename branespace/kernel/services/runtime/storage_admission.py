"""Engine-independent proof of the ordered canonical provider admission chain."""

from branespace.kernel.domain.substrate.storage import (
    CORE_STORE_EVENT_SOURCE,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)


def require_provider_admission_chain(
    events, *, initialization_sequence, revision, migration_digest=None
):
    if not events:
        if revision.revision != 1:
            raise CoreStorageUnavailable("Core provider admission receipt is missing.")
        return
    try:
        previous_sequence = initialization_sequence
        previous_digest = revision.identity.bootstrap_digest
        actual = None
        for expected_number, event in enumerate(events, start=2):
            payload = event.payload
            if set(payload) != {
                "identity",
                "revision",
                "artifact_digest",
                "binding_digest",
                "previous_binding_digest",
                "migration_digest",
            }:
                raise ValueError
            actual = CoreStorageRevision(
                CoreStoreIdentity(**payload["identity"]),
                payload["revision"],
                payload["artifact_digest"],
                payload["binding_digest"],
            )
            CoreStoreIdentity(
                revision.identity.store_id,
                revision.identity.history_id,
                revision.identity.initialization_id,
                payload["migration_digest"],
            )
            if (
                event.source != CORE_STORE_EVENT_SOURCE
                or event.actor_id != "local.node.operator"
                or actual.identity != revision.identity
                or actual.revision != expected_number
                or payload["previous_binding_digest"] != previous_digest
                or event.sequence <= previous_sequence
            ):
                raise ValueError
            previous_digest, previous_sequence = actual.binding_digest, event.sequence
        if actual != revision or (
            migration_digest is not None and payload["migration_digest"] != migration_digest
        ):
            raise ValueError
    except KeyError, TypeError, ValueError, CoreStorageUnavailable:
        raise CoreStorageUnavailable("Core provider admission contradicts its selection.") from None
