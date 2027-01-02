"""Selected application participants for host-index maintenance."""

from contextlib import contextmanager

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from branespace.kernel.services.permissions.scoped_grants import effective_scoped_grant

from ..sources.storage import (
    RelevanceSourceStorage,
    relevance_source_storage,
    require_relevance_storage_provider,
    runtime_relevance_storage_binding,
)


@contextmanager
def _admit_read(boundary):
    entered = False
    try:
        with boundary as selected:
            entered = True
            yield selected
    except TransactionAdmissionBusy as error:
        if entered or type(error) is not TransactionAdmissionBusy:
            raise
        from ..maintenance.contracts import ProjectionReadAdmissionBusy

        raise ProjectionReadAdmissionBusy(
            "Indexing is waiting for a database connection."
        ) from error


class ProjectionStorageSession:
    def __init__(self, source, *, scope=None, current_operation=None):
        self.source = source
        self.scope = scope
        self._read_completion = None
        self._planning_fixed = None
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
            facts = self.current_operation.read()
            return effective_scoped_grant(self.source.history, facts.grant, facts.grant_revision)
        if self._planning_fixed is not None:
            self._require_planning_current()
            selector = ScopedPermissionGrant(**identity)
            for value in self._planning_fixed.authority.scoped_grants:
                if value.selector == selector:
                    return effective_scoped_grant(
                        self.source.history, value.record, value.event_revision
                    )
        state = self.grants.get_current_with_event_revision(**identity)
        return effective_scoped_grant(self.source.history, *state)

    def acquire_planning_fixed(self, request):
        """Optional complete raw inputs; no phase or callback is hidden here."""
        from branespace.kernel.ports.relevance.planning_current import ProjectionPlanningFixedFacts

        read = (
            getattr(self.current_operation, "planning_facts", None)
            if self.current_operation is not None
            else getattr(self.source.session, "projection_planning_fixed_facts", None)
        )
        if not callable(read):
            return NotImplemented
        if self._planning_fixed is not None:
            raise CoreStorageUnavailable("Planning inputs were already acquired for this phase.")
        fixed = read(request)
        if fixed is NotImplemented:
            return fixed
        if (
            type(fixed) is not ProjectionPlanningFixedFacts
            or fixed.request != request
            or request.history != self.source.history
            or request.principal != self.source.principal
        ):
            raise CoreStorageUnavailable("Planning inputs differ from their selected owner.")
        fixed.__post_init__()
        self._planning_fixed = fixed
        return fixed

    def planning_promoted(self, **identity):
        if self._planning_fixed is None:
            return NotImplemented
        self._require_planning_current()
        payload = self._planning_fixed.request.record.authorization.payload
        expected = {
            name: payload[name]
            for name in (
                "source_plugin_id",
                "source_authority_id",
                "source_corpus_id",
                "provider_id",
                "provider_plugin_id",
            )
        }
        return self._planning_fixed.promoted if identity == expected else NotImplemented

    def _require_planning_current(self):
        if self.current_operation is not None:
            self.current_operation.read()
        else:
            self.source.session.require_coherent_read()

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

    @property
    def principal(self):
        return self._principal

    def execute_command(self, command):
        if command.expected_history != self._history or command.principal != self._principal:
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
            generation=generation,
            authorization_digest=authorization_digest,
            vector_space=vector_space,
            expected_history=self._history,
        ) as session:
            storage = self.bind_session(session)
            yield storage
            storage.source._require_current()

    @contextmanager
    def read_operation(self, request):
        boundary = self._provider.projection_operation_session(
            request,
            readonly=True,
            expected_history=self._history,
        )
        with _admit_read(boundary) as (session, scope, current):
            storage = self.bind_session(session, current_operation=current)
            yield storage
            current.refresh()
            storage.source._require_current()
        storage._read_completion = current

    @contextmanager
    def write_operation(self, request):
        """Acquire raw dependencies; the effect owner decides admission/release.

        In particular, a post-effect denial must not prevent recording its
        actual outcome. Source binding and permission policy run in the caller's
        inspector, after this native writer and exact fact bundle are acquired.
        """
        with self._provider.projection_operation_session(
            request,
            expected_history=self._history,
        ) as acquired:
            yield acquired

    @contextmanager
    def read(self, *, confirm_completion=False):
        """Establish ownership and read facts in one selected coherent snapshot."""
        if type(confirm_completion) is not bool:
            raise TypeError("Projection read confirmation must be explicit.")
        provider, history, principal = self._provider, self._history, self._principal
        completion = None
        with _admit_read(self._phase_session(readonly=True)) as owner:
            if (
                self._provider is not provider
                or self._history != history
                or self._principal != principal
            ):
                raise CoreStorageUnavailable("Projection read changed its selected owner.")
            completed_read = (
                getattr(owner, "admitted_read_with_completion", None)
                if confirm_completion
                else None
            )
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
        if (
            self._provider is not provider
            or self._history != history
            or self._principal != principal
        ):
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


_FIXED_WRITER_METHODS = tuple(
    (name, getattr(RelevanceProjectionStorage, name))
    for name in ("write", "bind_session", "_phase_session")
)


def uses_original_projection_writer(storage):
    """Fixed factories cannot replace a supplied host writer or session binder."""
    if type(storage) is not RelevanceProjectionStorage or not callable(
        getattr(storage.provider, "execute_projection_command", None)
    ):
        return False
    return all(
        getattr(getattr(storage, name), "__func__", None) is original
        for name, original in _FIXED_WRITER_METHODS
    )


_QUERY_READER_METHODS = tuple(
    (name, getattr(RelevanceProjectionStorage, name))
    for name in ("open", "read", "bind_session", "_phase_session")
)


def uses_original_projection_reader(storage):
    """Preserve a supplied reader's original open/snapshot behavior."""
    return type(storage) is RelevanceProjectionStorage and all(
        getattr(getattr(storage, name), "__func__", None) is original
        for name, original in _QUERY_READER_METHODS
    )


_OPERATION_METHODS = tuple(
    (name, getattr(RelevanceProjectionStorage, name))
    for name in ("read_operation", "write_operation", "bind_session")
)


def uses_original_projection_operation(storage):
    """A custom parent reader keeps its original separate admission path."""
    return type(storage) is RelevanceProjectionStorage and all(
        getattr(getattr(storage, name), "__func__", None) is original
        and getattr(getattr(storage, name), "__self__", None) is storage
        for name, original in _OPERATION_METHODS
    )
