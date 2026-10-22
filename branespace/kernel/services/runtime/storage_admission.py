"""Engine-independent canonical admission, including explicit recovery provenance."""

from branespace.kernel.domain.substrate.storage import (
    CORE_HISTORY_TRANSITION_EVENT,
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CoreHistoryTransition,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)


def require_provider_admission_chain(
    events, *, initialization_sequence, revision, migration_digest=None
):
    try:
        previous_sequence = initialization_sequence
        previous_digest = revision.identity.bootstrap_digest
        number, actual, current_migrations = 1, None, None
        for event in events:
            if (
                event.source != CORE_STORE_EVENT_SOURCE
                or event.actor_id != "local.node.operator"
                or event.sequence <= previous_sequence
            ):
                raise ValueError
            previous_sequence = event.sequence
            payload = event.payload
            if event.event_type == CORE_HISTORY_TRANSITION_EVENT:
                transition = CoreHistoryTransition.from_payload(payload)
                if transition.identity != revision.identity:
                    raise ValueError
                recovery = transition.recovery
                if recovery is None:
                    continue
                if (
                    recovery.source.revision != number
                    or recovery.source.binding_digest != previous_digest
                    or actual is not None
                    and recovery.source != actual
                    or current_migrations is not None
                    and current_migrations
                    != (recovery.source_migration_digest or recovery.migration_digest)
                ):
                    raise ValueError
                actual = recovery.target
                number, previous_digest = actual.revision, actual.binding_digest
                current_migrations = recovery.migration_digest
                continue
            if event.event_type != CORE_PROVIDER_ADMITTED_EVENT or set(payload) != {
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
                actual.identity != revision.identity
                or actual.revision != number + 1
                or payload["previous_binding_digest"] != previous_digest
            ):
                raise ValueError
            number, previous_digest = actual.revision, actual.binding_digest
            current_migrations = payload["migration_digest"]
        if actual is None:
            if revision.revision != 1:
                raise ValueError
        elif actual != revision or (
            migration_digest is not None and current_migrations != migration_digest
        ):
            raise ValueError
    except KeyError, TypeError, ValueError, CoreStorageUnavailable:
        raise CoreStorageUnavailable("Core provider admission contradicts its selection.") from None
