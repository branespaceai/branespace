"""Selected application participants for host-index maintenance."""

from contextlib import contextmanager

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from ..sources.storage import (
    RelevanceSourceStorage,
    relevance_source_storage,
    require_relevance_storage_provider,
    runtime_relevance_storage_binding,
)


class ProjectionStorageSession:
    def __init__(self, source, *, scope=None, current_operation=None):
        self.source = source
        self.scope = scope
        self._read_completion = None
        self.current_operation = current_operation
        session = source.session
        self.runtime = session.runtime
        self.grants = session.scoped_permissions
        self.projections = session.relevance_projections
        self.jobs = session.runtime_commands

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
        if (
            self.current_operation is not None
            and ScopedPermissionGrant(**identity) == self.current_operation.request.grant
        ):
            return self.current_operation.read().grant
        record, _ = self.grants.get_current_with_event_revision(**identity)
        return record

    def read_completed_unchanged(self):
        """The read was current at release; this is not authority for later work."""
        return self._read_completion is not None and self._read_completion.unchanged()


def projection_storage_owner(
    app_home, *, shared=None, storage_provider=None, expected_history=None, mounted_runtime=None
):
    """Compose one owner only for the exact already-selected database and history.

    Sharing transports does not adopt the supplied owner's pins. They must match
    the independently supplied admission; every phase still checks current facts.
    """
    if shared is None:
        return RelevanceProjectionStorage(
            app_home,
            storage_provider=storage_provider,
            expected_history=expected_history,
            mounted_runtime=mounted_runtime,
        )
    home = resolve_home(app_home)
    if mounted_runtime is not None:
        storage_provider, expected_history = runtime_relevance_storage_binding(
            mounted_runtime, home, provider=storage_provider, expected_history=expected_history
        )
    if (
        type(shared) is not RelevanceProjectionStorage
        or shared._home != home
        or shared.provider is not storage_provider
        or expected_history is None
        or shared.history != expected_history
    ):
        raise CoreStorageUnavailable("Shared relevance storage does not match selected admission.")
    return shared


@contextmanager
def projection_storage_snapshot(*, storage):
    """Read one coherent snapshot through the supplied storage owner."""
    if storage is None:
        raise CoreStorageUnavailable("Projection storage custody is unavailable.")
    with storage.read() as session:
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
        with self._provider.session(readonly=True) as session, session.read_snapshot():
            storage = self.bind_session(session)
            self._history = storage.source.history
            self._principal = storage.source.principal
            storage.source._require_current()

    @property
    def provider(self):
        return self._provider

    @property
    def history(self):
        return self._history

    def execute_command(self, command):
        if (command.expected_history != self._history or command.principal != self._principal):
            raise CoreStorageUnavailable("Projection command differs from its selected owner.")
        return self._provider.execute_projection_command(command)

    @contextmanager
    def _phase_session(self, *, readonly):
        """Borrow only for this boundary; the selected adapter owns idle reuse."""
        with self._provider.phase_session(
            readonly=readonly, expected_history=self._history
        ) as owner:
            yield owner

    def bind_session(self, session, *, scope=None, current_operation=None):
        """Compose owner checks within an already-open selected transaction."""
        source = RelevanceSourceStorage(
            session=session,
            expected_history=self._history,
            existing_snapshot=True,
            current_operation=current_operation,
        )
        if self._principal is not None and source.principal != self._principal:
            raise CoreStorageUnavailable("Index Job owner private scope changed.")
        return ProjectionStorageSession(source, scope=scope, current_operation=current_operation)

    @contextmanager
    def query_snapshot(self, *, generation, authorization_digest, vector_space):
        """Retain adapter serving custody for exactly this provider callback."""
        with self._provider.projection_query_session(
            generation=generation, authorization_digest=authorization_digest,
            vector_space=vector_space, expected_history=self._history,
        ) as session:
            storage = self.bind_session(session)
            yield storage
            storage.source._require_current()

    @contextmanager
    def read_operation(self, request):
        with self._provider.projection_operation_session(
            request, readonly=True, expected_history=self._history,
        ) as (session, scope, current):
            storage = self.bind_session(session, current_operation=current)
            yield storage
            current.refresh()
            storage.source._require_current()
        storage._read_completion = current

    @contextmanager
    def read(self):
        """Establish ownership and read facts in one selected coherent snapshot."""
        provider, history, principal = self._provider, self._history, self._principal
        completion = None
        with self._phase_session(readonly=True) as owner:
            if (self._provider is not provider or self._history != history
                    or self._principal != principal):
                raise CoreStorageUnavailable("Projection read changed its selected owner.")
            completed_read = getattr(owner, "admitted_read_with_completion", None)
            with owner.admitted_read() if completed_read is None else completed_read() as result:
                session = result[0]
                if completed_read is not None:
                    completion = result[2]
                storage = self.bind_session(session)
                yield storage
                storage.source._require_current()
        # A failing owner cleanup must withhold even a successfully confirmed read.
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise CoreStorageUnavailable("Projection read cleanup is unconfirmed.")
        if (self._provider is not provider or self._history != history
                or self._principal != principal):
            raise CoreStorageUnavailable("Projection read changed its selected owner.")
        storage._read_completion = completion

    @contextmanager
    def write(self, *, defer_unstarted=False):
        """Own one coordination writer and its permission/identity observations."""
        with (
            self._phase_session(readonly=False) as owner,
            owner.admitted_transaction(defer_unstarted=defer_unstarted) as (session, scope, _),
        ):
            storage = self.bind_session(session, scope=scope)
            yield storage
            storage.source._require_current(scope)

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


_FIXED_WRITER_METHODS = tuple((name, getattr(RelevanceProjectionStorage, name))
    for name in ("write", "bind_session", "_phase_session"))


def uses_original_projection_writer(storage):
    """Fixed factories cannot replace a supplied host writer or session binder."""
    return type(storage) is RelevanceProjectionStorage and all(
        getattr(getattr(storage, name), "__func__", None) is original
        for name, original in _FIXED_WRITER_METHODS
    )


_QUERY_READER_METHODS = tuple((name, getattr(RelevanceProjectionStorage, name))
    for name in ("open", "read", "bind_session", "_phase_session"))

def uses_original_projection_reader(storage):
    """Preserve a supplied reader's original open/snapshot behavior."""
    return type(storage) is RelevanceProjectionStorage and all(
        getattr(getattr(storage, name), "__func__", None) is original
        for name, original in _QUERY_READER_METHODS
    )
