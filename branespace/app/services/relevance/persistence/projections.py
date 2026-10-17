"""Selected application participants for host-index maintenance."""

from contextlib import contextmanager

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.extensions.runtime.service import RuntimeService

from ..sources.storage import (
    RelevanceSourceStorage,
    relevance_source_storage,
    require_relevance_storage_provider,
    runtime_relevance_storage_binding,
)


class ProjectionStorageSession:
    def __init__(self, source):
        self.source = source
        session = source.session
        self.runtime = session.runtime
        self.grants = session.scoped_permissions
        self.projections = session.relevance_projections
        self.jobs = RuntimeService(
            runtime=self.runtime, events=source.events, transactions=source.transactions
        )

    def snapshot(self):
        return self.source.snapshot()

    def transaction(self):
        return self.source.transaction()

    def admission_transaction(self):
        return self.source.admission_transaction()

    def operational_failure_services(self):
        """Compose reporting participants from this already-open projection session."""
        from branespace.app.services.operational_failures.commands import service_for_session

        return service_for_session(self.source.session, expected_history=self.source.history)

    @contextmanager
    def operational_failure_transaction(self):
        """Keep resolution and its owner evidence in the same fenced transaction."""
        service, _, _ = self.operational_failure_services()
        with self.transaction() as scope:
            yield service, scope

    def permission_record(self, **identity):
        record, _ = self.grants.get_current_with_event_revision(**identity)
        return record


@contextmanager
def projection_storage_snapshot(*, storage):
    """Read one coherent snapshot through the supplied storage owner."""
    if storage is None:
        raise CoreStorageUnavailable("Projection storage custody is unavailable.")
    with storage.open(readonly=True) as session, session.snapshot():
        yield session


class RelevanceProjectionStorage:
    """Capture one history and personal owner; opening never adopts another."""

    def __init__(
        self,
        app_home,
        *,
        storage_provider=None,
        expected_history=None,
        mounted_runtime=None,
    ):
        self._home = resolve_home(app_home)
        if mounted_runtime is not None:
            storage_provider, expected_history = runtime_relevance_storage_binding(
                mounted_runtime,
                self._home,
                provider=storage_provider,
                expected_history=expected_history,
            )
        self._provider = require_relevance_storage_provider(storage_provider)
        self._history, self._principal = expected_history, None
        with self.open(readonly=True) as storage, storage.snapshot():
            self._history = storage.source.history
            self._principal = storage.source.principal

    @property
    def provider(self):
        return self._provider

    @property
    def history(self):
        return self._history

    def bind_session(self, session):
        """Compose owner checks within an already-open selected transaction."""
        source = RelevanceSourceStorage(
            session=session, expected_history=self._history, existing_snapshot=True
        )
        if self._principal is not None and source.principal != self._principal:
            raise CoreStorageUnavailable("Index Job owner private scope changed.")
        return ProjectionStorageSession(source)

    @contextmanager
    def open(self, *, readonly=False):
        with relevance_source_storage(
            provider=self._provider,
            readonly=readonly,
            expected_history=self._history,
        ) as source:
            if self._principal is not None and source.principal != self._principal:
                raise CoreStorageUnavailable("Index Job owner private scope changed.")
            yield ProjectionStorageSession(source)
