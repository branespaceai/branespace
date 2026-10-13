"""Namespace-fenced composition for existing explicit captain configuration owners.

Store participants and transaction scopes remain native. This wrapper only adds
managed namespace admission around the existing owners' transaction/snapshot
entrypoints; it is not a new data adapter or a remote administrative API.
"""

from contextlib import contextmanager

from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)


class ManagedOperatorStorage:
    def __init__(self, storage, namespace):
        self._storage, self._namespace = storage, namespace

    @contextmanager
    def session(self, *, readonly=False):
        with self._storage.session(readonly=readonly) as session:
            yield _OperatorSession(session, self._namespace)

    def runtime_session(self, *, readonly=False):
        return self.session(readonly=readonly)

    def preparation_reader(self):
        return _OperatorChangeReader(self)


class _OperatorSession:
    def __init__(self, session, namespace):
        self._session, self._namespace = session, namespace
        self.transactions = self
        self.events, self.lifecycle, self.presets = (
            session.events,
            session.lifecycle,
            session.presets,
        )
        self.scoped_permissions = session.scoped_permissions
        self.history = session.history
        self.preparation_changes = session.preparation_changes
        # Runtime registration failures use the existing canonical status owner.
        self.branes, self.relations = session.branes, session.relations
        self.operational_failures = session.operational_failures

    @contextmanager
    def transaction(self):
        with self._namespace.admission(self._session), self._session.transaction() as scope:
            # This executes after the real writer gate, including for callers
            # using session.transactions.transaction(). No scope is re-created.
            self.require_participants(scope)
            yield scope

    def require_participants(self, scope):
        self._session.require_participants(scope)
        self._namespace.validate_transaction(self._session, scope)

    def require_active(self, scope):
        self.require_participants(scope)

    def require_rolled_back(self, scope):
        self._session.transactions.require_rolled_back(scope)

    @contextmanager
    def read_snapshot(self):
        # Admit immediately before opening the new snapshot. A session handle
        # alone never permits disclosure after a drain.
        with self._namespace.admission(self._session), self._session.read_snapshot():
            yield


class _OperatorChangeReader:
    def __init__(self, provider):
        self._provider = provider
        self._closed = False

    def read(self, *, cursor=None, max_events=512, runtime_only=False):
        if self._closed:
            raise ProfilePreparationChangesUnavailable("Managed preparation reader is closed.")
        with self._provider.session(readonly=True) as session, session.read_snapshot():
            return session.preparation_changes.read(
                cursor=cursor, max_events=max_events, runtime_only=runtime_only
            )

    def read_runtime_history(self, **_selectors):
        raise ProfilePreparationChangesUnavailable(
            "Historical embedding preparation is outside managed model-only configuration."
        )

    def close(self):
        self._closed = True
