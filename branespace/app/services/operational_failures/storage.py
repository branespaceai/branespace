"""Compose operational inspection and recovery from the captured Core owner."""

from contextlib import contextmanager

from branespace.app.services.relevance.persistence.projections import ProjectionStorageSession
from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable

from .commands import service_for_session


class OperationalStorage:
    def __init__(self, *, session, expected_history=None):
        if session is None:
            raise OperationalStatusUnavailable("selected operational storage is required")
        self.session = session
        with session.read_snapshot():
            self.history = session.history.require_current(
                session.admitted_history if expected_history is None else expected_history
            )
            self._require_personal_scope()
        self.service, self.transactions, self.store = service_for_session(
            session, expected_history=self.history
        )
        self.lifecycle, self.tools = session.lifecycle, session.tool_invocations
        self.queries = session.relevance_queries
        self._relevance = ProjectionStorageSession(
            RelevanceSourceStorage(session=session, expected_history=self.history)
        )

    def relevance_storage(self, *, scope=None):
        """Borrow the same source/Job participants; never open a nested snapshot."""
        self._relevance.source._require_current(scope)
        return self._relevance

    def _require_personal_scope(self):
        # This is the local operator surface. A shared namespace needs its own
        # resource-scoped operational reader; its existence grants no global view.
        if self.session.local_identity.read() is None:
            raise OperationalStatusUnavailable("local operational scope is unavailable")

    @contextmanager
    def snapshot(self):
        with self.session.read_snapshot():
            self.session.history.require_current(self.history)
            self._require_personal_scope()
            yield
            self.session.history.require_current(self.history)

    def require_runtime_history(self, mounted):
        publication = mounted.loading_result._publication_metadata
        if publication is None or publication.history != self.history:
            raise OperationalStatusUnavailable("recovery runtime history changed")


@contextmanager
def operational_storage(*, provider, readonly=False, expected_history=None):
    with provider.session(readonly=readonly) as session:
        yield OperationalStorage(session=session, expected_history=expected_history)
