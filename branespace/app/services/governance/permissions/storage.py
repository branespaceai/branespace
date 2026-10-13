"""Selected, pinned persistence for the existing personal permission owner."""

from contextlib import contextmanager

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.governance.permissions import (
    PermissionGrantReadError,
    ScopedPermissionGrantReadError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)


def select_permission_storage(home, storage_provider=None):
    if storage_provider is not None:
        return storage_provider
    try:
        return select_core_storage(resolve_home(home)).conversation_storage()
    except CoreStorageUnavailable:
        raise PermissionGrantReadError("Permission persistence is unavailable.") from None


@contextmanager
def permission_read_session(home, storage_provider=None, *, runtime_loading_result=None):
    try:
        provider = select_permission_storage(home, storage_provider)
        with provider.session(readonly=True) as session, session.read_snapshot():
            if runtime_loading_result is not None:
                publication = runtime_loading_result._publication_metadata
                if publication is None or publication.home != resolve_home(home):
                    raise PermissionGrantReadError("Permission runtime publication is unavailable.")
                changes = session.preparation_changes.read(
                    cursor=publication.cursor, runtime_only=True
                )
                if changes.invalidate_all or changes.changed_keys:
                    raise PermissionGrantReadError("Permission runtime publication changed.")
            yield session
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        ProfilePreparationChangesUnavailable,
        TransactionError,
    ):
        raise PermissionGrantReadError("Permission persistence is unavailable.") from None


def read_permission_grants(
    home,
    *,
    storage_provider=None,
    caller_plugin_id=None,
    capability_name=None,
    status=None,
    limit=100,
    runtime_loading_result=None,
):
    with permission_read_session(
        home, storage_provider, runtime_loading_result=runtime_loading_result
    ) as session:
        return session.permissions.list_filtered_grants(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            status=status,
            limit=limit,
        )


@contextmanager
def runtime_authority_transaction(
    *, home, runtime_loading_result, storage_provider: ConversationStorageProvider
):
    """Commit authority against the exact runtime's storage, history and current facts."""
    publication = _require_authority_publication(
        home=home, runtime_loading_result=runtime_loading_result, storage_provider=storage_provider
    )
    committed = False
    try:
        with storage_provider.session() as session:
            with session.transaction() as scope:
                session.require_participants(scope)
                session.history.require_current(publication.history, scope=scope)
                session.preparation_changes.require_runtime_current(publication.cursor, scope=scope)
                yield session, scope
            committed = True
    except TransactionOutcomeUnknownError:
        raise
    except Exception as exc:
        if committed:
            raise TransactionOutcomeUnknownError(
                "Authority acknowledgement is unavailable."
            ) from exc
        raise


@contextmanager
def runtime_authority_snapshot(
    *, home, runtime_loading_result, storage_provider: ConversationStorageProvider
):
    """Read exact authority from a coherent snapshot of the admitted runtime history."""
    publication = _require_authority_publication(
        home=home, runtime_loading_result=runtime_loading_result, storage_provider=storage_provider
    )
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        session.require_coherent_read()
        session.history.require_current(publication.history)
        changes = session.preparation_changes.read(cursor=publication.cursor, runtime_only=True)
        if changes.invalidate_all or changes.changed_keys:
            raise ScopedPermissionGrantReadError("Exact authority runtime changed.")
        yield session


def _require_authority_publication(*, home, runtime_loading_result, storage_provider):
    publication = getattr(runtime_loading_result, "_publication_metadata", None)
    if (
        storage_provider is None
        or publication is None
        or publication.storage_provider is not storage_provider
        or publication.history is None
        or publication.home != resolve_home(home)
        or not runtime_loading_result.active_capabilities.sealed
    ):
        raise ScopedPermissionGrantReadError("Exact authority runtime is unavailable.")
    return publication
