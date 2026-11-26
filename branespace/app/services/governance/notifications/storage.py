"""The existing local inbox composed from one selected persistence session."""

from contextlib import ExitStack, contextmanager

from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.notifications import NotificationsUnavailable
from branespace.kernel.services.status.notifications import NotificationService


def require_local_notification_scope(storage):
    # This inbox belongs to the canonically bound personal operator. Neither
    # an engine nor an unowned namespace establishes that identity.
    identity = storage.local_identity.read()
    if identity is None:
        raise NotificationsUnavailable("local notification scope is unavailable")
    return PrincipalScope(identity.principal_id, identity.private_space_id)


@contextmanager
def notification_session(provider, *, readonly=False, expected_history=None, require_active=None):
    with notification_storage(
        provider,
        readonly=readonly,
        expected_history=expected_history,
        require_active=require_active,
    ) as (storage, scope, _):
        yield notification_service(storage), scope


def notification_service(storage):
    return NotificationService(
        store=storage.notifications,
        events=storage.events,
        branes=storage.branes,
        relations=storage.relations,
        transactions=storage.transactions,
        commands=getattr(storage, "brane_commands", None),
    )


@contextmanager
def notification_storage(
    provider,
    *,
    readonly=False,
    expected_history=None,
    require_active=None,
    private_read=None,
    publishing=False,
):
    """Keep each inbox operation with one selected storage owner."""
    if not readonly and require_active is None:
        with provider.phase_session(expected_history=expected_history) as owner:
            select = getattr(type(owner), "select_private_conversation", None)
            if select is not None and private_read is not None:
                select(owner, private_read)
            # Publication accounts for its writes in an observed phase. Read and
            # dismiss append their event and update the inbox in an ordinary writer.
            admitted = getattr(type(owner), "admitted_transaction", None) if publishing else None
            with owner.transaction() if admitted is None else admitted(owner) as opened:
                if admitted is None:
                    storage, scope = opened
                else:
                    storage, scope, _ = opened
                yield storage, scope, require_local_notification_scope(storage)
        _require_cleanup(storage)
        return
    if require_active is not None:
        require_active()
    options = {} if require_active is None else {"wait_for_locks": False}
    admitted_read = readonly and expected_history is not None and require_active is None
    with ExitStack() as resources:
        if admitted_read:
            owner = resources.enter_context(
                provider.phase_session(readonly=True, expected_history=expected_history)
            )
            storage, _ = resources.enter_context(owner.admitted_read())
            scope = None
        else:
            storage = resources.enter_context(provider.session(readonly=readonly, **options))
            if require_active is not None:
                require_active()
            owner = storage.read_snapshot() if readonly else storage.transactions.transaction()
            scope = resources.enter_context(owner)
        # We own both participant checks. No further validation query may run
        # between a callback's final active check and dispatching COMMIT.
        if not readonly:
            storage.require_participants(scope)
        history = storage.history.require_current(
            (storage.admitted_history if expected_history is None else expected_history),
            scope=scope,
        )
        principal = require_local_notification_scope(storage)
        if require_active is not None:
            require_active()
        yield storage, scope, principal
        storage.history.require_current(history, scope=scope)
        if not readonly:
            storage.require_participants(scope)
        if require_active is not None:
            require_active()
    if admitted_read:
        _require_cleanup(storage)


def _require_cleanup(storage):
    cleanup = getattr(storage, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise NotificationsUnavailable("Notification storage cleanup is unconfirmed.")
