"""Compose operational inspection and recovery from the captured Core owner."""

from contextlib import contextmanager, nullcontext

from branespace.app.services.relevance.persistence.projections import ProjectionStorageSession
from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable

from .commands import service_for_session


class OperationalStorage:
    def __init__(self, *, session, expected_history=None, existing_snapshot=False):
        if session is None:
            raise OperationalStatusUnavailable("selected operational storage is required")
        self.session = session
        self._existing_snapshot = existing_snapshot
        with nullcontext() if existing_snapshot else session.read_snapshot():
            session.require_coherent_read()
            self.history = session.require_observed_history(
                session.admitted_history if expected_history is None else expected_history
            )
            self._principal = self._personal_scope()
        self.service, self.transactions, self.store = service_for_session(
            session, expected_history=self.history
        )
        self.lifecycle, self.tools = session.lifecycle, session.tool_invocations
        self.queries = session.relevance_queries
        self._relevance = None

    def relevance_storage(self, *, scope=None):
        """Borrow the same source/Job participants; never open a nested snapshot."""
        if self._relevance is None:
            self._relevance = ProjectionStorageSession(
                RelevanceSourceStorage(
                    session=self.session, expected_history=self.history, existing_snapshot=True
                )
            )
        self._relevance.source._require_current(scope)
        if self._relevance.source.principal != self._principal:
            raise OperationalStatusUnavailable("local operational scope changed")
        return self._relevance

    def _personal_scope(self):
        # This is the local operator surface. A shared namespace needs its own
        # resource-scoped operational reader; its existence grants no global view.
        identity = self.session.local_identity.read()
        if identity is None:
            raise OperationalStatusUnavailable("local operational scope is unavailable")
        return PrincipalScope(identity.principal_id, identity.private_space_id)

    @contextmanager
    def snapshot(self):
        with nullcontext() if self._existing_snapshot else self.session.read_snapshot():
            self.session.require_coherent_read()
            self.session.require_observed_history(self.history)
            if self._personal_scope() != self._principal:
                raise OperationalStatusUnavailable("local operational scope changed")
            yield
            self.session.require_observed_history(self.history)

    def require_runtime_history(self, mounted):
        publication = mounted.loading_result._publication_metadata
        if publication is None or publication.history != self.history:
            raise OperationalStatusUnavailable("recovery runtime history changed")


@contextmanager
def operational_storage(*, provider, readonly=False, expected_history=None):
    if readonly and expected_history is not None:
        with (
            provider.phase_session(readonly=True, expected_history=expected_history) as owner,
            owner.admitted_read() as (session, _),
        ):
            yield OperationalStorage(
                session=session, expected_history=expected_history, existing_snapshot=True
            )
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise OperationalStatusUnavailable("Operational read cleanup is unconfirmed.")
        return
    with provider.session(readonly=readonly) as session:
        yield OperationalStorage(session=session, expected_history=expected_history)
