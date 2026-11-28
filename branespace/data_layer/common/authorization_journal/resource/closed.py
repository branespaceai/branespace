"""Operation-owned resource facts from fixed, callback-free acquisitions.

This owner retains its exact selected provider and detached facts, never a native
session. Every call starts a fresh coherent snapshot and returns only after both
snapshot cleanup and the provider's lease cleanup succeed. Its observation is
the engine's snapshot visibility cut, not a transferable authorization decision.
Generic callback-bearing observation phases keep their independent confirmation.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from threading import get_ident
from weakref import ref

from branespace.data_layer.common.transactions.fact_readers import (
    closed_read_boundary,
    closed_read_phase,
)
from branespace.data_layer.common.transactions.phase import (
    DeferredStorageSession,
    closed_writer_phase,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.external_authorizations.resources import OAuthResourceReadRequest
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from .observation import ResourcePhaseReader


@dataclass(frozen=True, slots=True)
class ResourceReadObservation:
    """Raw records valid only for their owner's most recent closed acquisition."""

    _owner: object
    _serial: int
    _facts: object

    def require_issued(self):
        owner = self._owner()
        if (
            owner is None
            or owner._closed
            or owner._busy
            or owner._thread != get_ident()
            or owner._serial != self._serial
        ):
            raise TransactionScopeError("Resource observation lifetime has ended.")
        self._facts.require_issued()

    @property
    def history(self):
        self.require_issued()
        return self._facts.history

    @property
    def revision(self):
        self.require_issued()
        return self._facts.revision

    @property
    def runtime_cursor(self):
        self.require_issued()
        return self._facts.runtime_cursor

    @property
    def permissions(self):
        self.require_issued()
        return self._facts.permissions

    @property
    def current(self):
        self.require_issued()
        return self._facts.current

    @property
    def inputs(self):
        self.require_issued()
        return self._facts.inputs

    @property
    def activations(self):
        self.require_issued()
        return self._facts.activations

    @property
    def invocation(self):
        self.require_issued()
        return self._facts.invocation

    @property
    def connection_type_id(self):
        self.require_issued()
        return self._facts.connection_type_id

    def require_permissions_selector(self, caller_plugin_id, capability_name):
        self.require_issued()
        self._facts.require_permissions_selector(caller_plugin_id, capability_name)

    def require_runtime_cursor(self, expected):
        self.require_issued()
        self._facts.require_runtime_cursor(expected)

    def require_oauth_fence(self, reservation):
        self.require_issued()
        self._facts.require_oauth_fence(reservation)

    def prepare_oauth_fences(self, fields):
        self.require_issued()
        return self._facts.prepare_oauth_fences(fields)


class LogicalResourceReadOwner:
    """The factory is adapter-owned; callers can supply only typed selectors."""

    __slots__ = (
        "_provider",
        "_history",
        "_request",
        "_reader",
        "_thread",
        "_busy",
        "_closed",
        "_serial",
        "__weakref__",
    )

    def __init__(self, provider, expected_history):
        if type(expected_history) is not CoreHistoryAdmission:
            raise TransactionScopeError("Resource reads require captured history.")
        self._provider, self._history = provider, expected_history
        self._request = self._reader = None
        self._thread = get_ident()
        self._busy = self._closed = False
        self._serial = 0

    def _require_idle(self):
        if self._closed or self._busy or self._thread != get_ident():
            raise TransactionScopeError("Resource observation owner is unavailable or active.")

    def read_current(self, request):
        self._require_idle()
        if type(request) is not OAuthResourceReadRequest:
            raise TransactionScopeError("Resource observation requires typed selectors.")
        if self._request is not None and self._request != request:
            raise TransactionScopeError("Resource observation cannot replace sealed selectors.")
        cursor = request.runtime_cursor
        if (cursor.store_id, cursor.history_id) != (
            self._history.identity.store_id,
            self._history.history_id,
        ):
            raise TransactionScopeError("Resource observation belongs to another history.")
        self._request, self._busy = request, True
        self._serial += 1
        try:
            with closed_read_phase(self._provider, expected_history=self._history) as owner:
                if (
                    type(owner) is not DeferredStorageSession
                    or owner._closed
                    or owner._entered
                    or owner._used
                    or owner._refresh_only
                    or owner._source_only
                    or owner._resource_only
                    or owner._thread != get_ident()
                ):
                    raise TransactionScopeError(
                        "Resource acquisition requires a fresh native owner."
                    )
                session = owner._session
                if session.transactions._storage_phase is not None:
                    raise TransactionScopeError("Resource acquisition requires a fresh snapshot.")
                if self._reader is None:
                    self._reader = session.oauth_resource_reader()
                    if type(self._reader) is not ResourcePhaseReader:
                        raise AuthorizationCeremonyUnavailable
                    from branespace.data_layer.common.authorization_journal.phase.components import (
                        fixed_resource_components,
                    )

                    self._reader._reader._components = fixed_resource_components(
                        self._reader._reader._components,
                    )
                if type(self._reader) is not ResourcePhaseReader:
                    raise AuthorizationCeremonyUnavailable
                facts = _read(owner, self._reader, request)
                if self._closed:
                    raise TransactionScopeError("Resource owner closed during its acquisition.")
            # Neither the backing nor selectors become reusable before successful
            # native lease exit. Returned DTO mutation cannot alter this backing.
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is not None and cleanup.confirmed is not True:
                raise AuthorizationCeremonyUnavailable
            self._reader.accept_selectors(facts)
            return ResourceReadObservation(ref(self), self._serial, facts)
        except BaseException:
            self.close()
            raise
        finally:
            self._busy = False

    def close(self):
        self._closed = True
        if self._reader is not None:
            self._reader.close()
            self._reader = None
        self._request = None

    def execute_command(self, command, *, environment):
        """Run one exact contract command; no session or callback escapes."""
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization import (
            direct_environment,
        )

        from .direct_invocations import execute_fixed_resource

        self._require_idle()
        request = self._request
        if (
            request is None
            or self._reader is None
            or type(environment) is not direct_environment.OAuthDirectEnvironment
            or environment.source.runtime_history != self._history
            or environment.source.runtime_cursor != request.runtime_cursor
            or environment.source.publication_plugin_ids != request.plugin_ids
            or (
                environment.invocation_id,
                environment.caller.plugin_id,
                environment.provider.capability_name,
                environment.source.registration.payload["connection_type_id"],
            )
            != (
                request.invocation_id,
                request.caller_plugin_id,
                request.capability_name,
                request.connection_type_id,
            )
        ):
            raise TransactionScopeError("Resource command changed its sealed operation.")
        # Retire issued observations before the writer. Only detached ceremony
        # provenance survives a confirmed fixed resource-ledger command; the
        # next read proves its dependency and reacquires every direct authority.
        self._serial += 1
        self._reader._pending = None
        self._reader._decoder.clear()
        self._busy = True
        try:
            dialect = self._reader._reader._components.dialect
            if dialect == "sqlite":
                from branespace.data_layer.sqlite.transactions.fixed_refresh import (
                    resource_write_phase,
                )

                native = resource_write_phase(self._provider, expected_history=self._history)
            else:
                native = self._provider.phase_session(
                    readonly=False, expected_history=self._history
                )
            with closed_writer_phase(native) as owner:
                if not owner._resource_only:
                    owner.restrict_to_oauth_resource()
                result = execute_fixed_resource(
                    owner,
                    command,
                    environment=environment,
                    request=request,
                )
                session = owner._session
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is not None and cleanup.confirmed is not True:
                raise TransactionOutcomeUnknownError("Resource writer cleanup is unconfirmed.")
            return result
        except TransactionOutcomeUnknownError:
            self.close()
            raise
        except BaseException:
            if self._reader is not None:
                self._reader.discard()
            raise
        finally:
            # Failed writers retire every retained fact. Successful fixed
            # commands retain provenance only, never the old issued authority.
            # No command is retried here.
            self._busy = False

    def discard_retained_facts(self):
        self._require_idle()
        self._serial += 1
        if self._reader is not None:
            # Sealed operation/history/selector coordinates remain unchanged.
            self._reader.discard()


def _read(owner, reader, request):
    session, proof = owner._session, owner._session._idle_proof
    owner._entered = owner._used = True
    try:
        reader._require(session)
        if proof is not None:
            proof.begin_snapshot()
        # Private SQLite/PostgreSQL statement profiles consume one complete result.
        # An invalidated probe is discarded; its full successor provides all facts
        # at its own fresh visibility cut. Other profiles retain coherent snapshots.
        with closed_read_boundary(session, reader._reader._components.dialect):
            _, facts = ResourcePhaseReader.acquire(
                reader,
                session,
                connection_type_id=request.connection_type_id,
                invocation_id=request.invocation_id,
                caller_plugin_id=request.caller_plugin_id,
                capability_name=request.capability_name,
                plugin_ids=request.plugin_ids,
                runtime_cursor=request.runtime_cursor,
            )
        reader._require(session)
        if owner._closed:
            raise TransactionScopeError("Resource native owner closed during acquisition.")
        if proof is not None:
            proof.settle_snapshot()
        return facts
    except BaseException:
        if proof is not None:
            proof.fail()
        raise
    finally:
        owner._entered = False


@contextmanager
def resource_read_session(provider, *, expected_history):
    owner = LogicalResourceReadOwner(provider, expected_history)
    try:
        yield owner
    finally:
        owner.close()
