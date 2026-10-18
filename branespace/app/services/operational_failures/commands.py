"""Small transaction adapters for host-authored operational observations."""

from contextlib import contextmanager

from branespace.kernel.services.status.operational import OperationalFailureService


class _OperationalTransactions:
    """Bind every operational graph participant to the selected owner's session."""

    def __init__(self, session, expected_history=None):
        self._session = session
        self._expected_history = expected_history

    def require_active(self, scope):
        self._session.require_participants(scope)
        self._session.history.require_current(self._expected_history, scope=scope)

    @contextmanager
    def transaction(self):
        with self._session.transactions.transaction() as scope:
            self.require_active(scope)
            yield scope
            self.require_active(scope)


def service_for_session(session, *, expected_history=None):
    transactions = _OperationalTransactions(session, expected_history)
    store = session.operational_failures
    return (
        OperationalFailureService(
            store=store,
            events=session.events,
            branes=session.branes,
            relations=session.relations,
            transactions=transactions,
        ),
        transactions,
        store,
    )


@contextmanager
def _operational_services(*, readonly=False, storage_provider, expected_history=None):
    with storage_provider.session(readonly=readonly) as session:
        if readonly:
            with session.read_snapshot():
                history = session.history.require_current(
                    session.admitted_history if expected_history is None else expected_history
                )
                yield service_for_session(session, expected_history=history)
                session.history.require_current(history)
        else:
            yield service_for_session(session, expected_history=expected_history)


def record_observation(home, observation, *, storage_provider, expected_history=None):
    """Report a known boundary failure without replacing its original outcome."""
    try:
        with _operational_services(
            storage_provider=storage_provider, expected_history=expected_history
        ) as owners:
            service, transactions, _ = owners
            with transactions.transaction() as scope:
                return service.observe_failure(observation, scope=scope)
    except Exception:
        mark_reporting_unavailable(home)
        return None


def read_active_failure(problem_key, *, storage_provider, expected_history=None):
    """Capture an optional prior revision; None supplies no resolution proof."""
    try:
        with _operational_services(
            readonly=True,
            storage_provider=storage_provider,
            expected_history=expected_history,
        ) as (_, _, store):
            store.require_ready()
            return store.get_active(problem_key)
    except Exception:
        # A lookup loses no new observation. Skip conditional resolution; later
        # failures still publish independently and status validates its own read.
        return None


def resolve_observation(
    home,
    failure_id,
    expected_revision,
    evidence,
    *,
    storage_provider,
    expected_history=None,
):
    from branespace.kernel.domain.substrate.operational_failures import OperationalFailureConflict

    try:
        with _operational_services(
            storage_provider=storage_provider, expected_history=expected_history
        ) as owners:
            service, transactions, _ = owners
            with transactions.transaction() as scope:
                return service.resolve_failure(
                    failure_id=failure_id,
                    expected_revision=expected_revision,
                    evidence=evidence,
                    scope=scope,
                )
    except OperationalFailureConflict:
        return None
    except Exception:
        mark_reporting_unavailable(home)
        return None


def mark_reporting_unavailable(home, *, storage_provider=None):
    import logging

    from branespace.data_layer.sqlite.operational_failures.reporting_health import (
        mark_reporting_unavailable as mark,
    )

    # This negative local marker is separate custody from either selected Core
    # database. Failure never opens or creates a fallback SQLite authority.
    try:
        mark(home)
    except OSError:
        # No storage guarantee is possible when both the ledger and local
        # completeness marker are unwritable. Never expose the exception/path.
        logging.getLogger(__name__).error("operational_reporting_unavailable")
