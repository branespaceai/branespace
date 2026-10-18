"""The existing local inbox composed from one selected persistence session."""

from contextlib import contextmanager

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
    if require_active is not None:
        require_active()
    options = {} if require_active is None else {"wait_for_locks": False}
    with provider.session(readonly=readonly, **options) as storage:
        if require_active is not None:
            require_active()
        # We own both participant checks. No further validation query may run
        # between a callback's final active check and dispatching COMMIT.
        owner = storage.read_snapshot() if readonly else storage.transactions.transaction()
        with owner as scope:
            if not readonly:
                storage.require_participants(scope)
            history = storage.history.require_current(
                (storage.admitted_history if expected_history is None else expected_history),
                scope=scope,
            )
            require_local_notification_scope(storage)
            if require_active is not None:
                require_active()
            yield (
                NotificationService(
                    store=storage.notifications,
                    events=storage.events,
                    branes=storage.branes,
                    relations=storage.relations,
                    transactions=storage.transactions,
                ),
                scope,
            )
            storage.history.require_current(history, scope=scope)
            if not readonly:
                storage.require_participants(scope)
            if require_active is not None:
                require_active()
